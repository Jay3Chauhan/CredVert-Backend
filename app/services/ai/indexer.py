"""
Builds and refreshes the search index.

Safe to run at any time: only changed passages are written, and embedding picks up where it
stopped, so a small free quota fills the index over several runs. Search works meanwhile
through full-text matching.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.redis_client import redis_service
from app.models.ai import AiConversation, AiDocument
from app.models.card import CreditCard
from app.models.card_tab import CardTab
from app.services.ai.catalog import catalog_cache
from app.services.ai.embeddings import (
    EmbeddingError,
    EmbeddingQuotaError,
    embed_documents,
    embeddings_enabled,
)
from app.services.ai.knowledge import Passage, card_passages, embedding_text, guide_passages

_PACIFIC = timezone(timedelta(hours=-8))  # Google's quota day. An hour off in summer is fine.
INDEX_LOCK_KEY = "lock:ai:index"
ANSWER_CACHE_PREFIX = "ai:answer:"
_CARD_BATCH = 100
_EMBED_BATCH = 20
_QUOTA_WAIT_SECONDS = 65
_MAX_QUOTA_WAITS = 2


async def run_index(embed: bool = True) -> dict[str, Any]:
    """Refreshes passages, then embeddings. One run at a time across workers."""
    if not await redis_service.acquire_lock(INDEX_LOCK_KEY, ttl_seconds=7200):
        return {"status": "already_running"}
    try:
        async with AsyncSessionLocal() as db:
            result: dict[str, Any] = {"status": "ok", **await _sync_passages(db)}
        if result["written"] or result["deleted"]:
            await redis_service.invalidate_pattern(f"{ANSWER_CACHE_PREFIX}*")
        if embed and embeddings_enabled():
            result["embedded"] = await _embed_pending()
        logger.info(f"AI index finished: {result}")
        return result
    finally:
        await redis_service.release_lock(INDEX_LOCK_KEY)


async def _sync_passages(db: AsyncSession) -> dict[str, int]:
    catalog_cache.invalidate()
    snapshot = await catalog_cache.get(db)
    existing = {
        key: (row_id, digest)
        for row_id, key, digest in await db.execute(
            select(AiDocument.id, AiDocument.source_key, AiDocument.content_hash)
        )
    }
    seen: set[str] = set()
    written = 0

    async def store(passages: list[Passage]) -> int:
        changed = 0
        for p in passages:
            seen.add(p.source_key)
            row_id, digest = existing.get(p.source_key, (None, None))
            if digest == p.content_hash:
                continue
            values = {
                "source_type": p.source_type,
                "section": p.section,
                "card_id": p.card_id,
                "title": p.title[:300],
                "content": p.content,
                "content_hash": p.content_hash,
                "source_url": p.source_url,
                "embedding": None,
                "embedding_model": None,
            }
            if row_id is None:
                db.add(AiDocument(source_key=p.source_key, **values))
            else:
                await db.execute(update(AiDocument).where(AiDocument.id == row_id).values(**values))
            changed += 1
        await db.commit()
        db.expunge_all()
        return changed

    written += await store(guide_passages(datetime.now(timezone.utc).date()))
    # Tab JSON is about 20 MB, so it is read in slices to stay inside the container's memory.
    ids = [c.id for c in snapshot.cards]
    for start in range(0, len(ids), _CARD_BATCH):
        batch = ids[start : start + _CARD_BATCH]
        tabs: dict[int, dict[str, Any]] = {}
        for card_id, name, content in await db.execute(
            select(CardTab.card_id, CardTab.tab_name, CardTab.raw_content).where(
                CardTab.card_id.in_(batch), CardTab.tab_name != "earn-categories"
            )
        ):
            tabs.setdefault(card_id, {})[name] = content
        passages = [p for i in batch for p in card_passages(snapshot.by_id[i], tabs.get(i, {}))]
        written += await store(passages)

    stale = [row_id for key, (row_id, _) in existing.items() if key not in seen]
    if stale:
        await db.execute(delete(AiDocument).where(AiDocument.id.in_(stale)))
        await db.commit()
    return {"passages": len(seen), "written": written, "deleted": len(stale)}


async def _embed_pending() -> int:
    """Embeds passages that have no current vector: guides first, then cards people can get."""
    pending = or_(
        AiDocument.embedding_model.is_(None),
        AiDocument.embedding_model != settings.AI_EMBEDDING_MODEL,
    )
    midnight = datetime.now(_PACIFIC).replace(hour=0, minute=0, second=0, microsecond=0)
    async with AsyncSessionLocal() as db:
        used = await db.scalar(
            select(func.count()).where(
                AiDocument.embedding_model == settings.AI_EMBEDDING_MODEL,
                AiDocument.updated_at >= midnight,
            )
        )
    left = settings.AI_INDEX_DAILY_EMBEDDINGS - (used or 0)
    done = quota_waits = 0
    while True:
        if done >= left:
            logger.info(
                f"Embedded {done} passages. Today's share is used, so the next run continues."
            )
            return done
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(
                        AiDocument.id, AiDocument.title, AiDocument.content, AiDocument.content_hash
                    )
                    .outerjoin(CreditCard, CreditCard.id == AiDocument.card_id)
                    .where(pending)
                    .order_by(
                        case((AiDocument.source_type == "guide", 0), else_=1),
                        CreditCard.is_popular.desc(),
                        CreditCard.is_currently_issuing.desc(),
                        AiDocument.id,
                    )
                    .limit(min(_EMBED_BATCH, left - done))
                )
            ).all()
        if not rows:
            return done
        try:
            vectors = await embed_documents([embedding_text(r.title, r.content) for r in rows])
        except EmbeddingQuotaError:
            # Usually the per-minute limit. After two waits it is the daily one.
            if quota_waits == _MAX_QUOTA_WAITS:
                logger.warning(
                    f"Embedding quota used up after {done} passages. The next run continues."
                )
                return done
            quota_waits += 1
            await asyncio.sleep(_QUOTA_WAIT_SECONDS)
            continue
        except EmbeddingError as exc:
            logger.error(f"Embedding stopped after {done} passages: {exc}")
            return done
        quota_waits = 0
        async with AsyncSessionLocal() as db:
            for row, vector in zip(rows, vectors):
                await db.execute(
                    update(AiDocument)
                    # The hash check drops the vector if the text changed meanwhile.
                    .where(AiDocument.id == row.id, AiDocument.content_hash == row.content_hash)
                    .values(embedding=vector, embedding_model=settings.AI_EMBEDDING_MODEL)
                )
            await db.commit()
        done += len(rows)


async def delete_expired_conversations(db: AsyncSession) -> int:
    now = datetime.now(timezone.utc)
    result = await db.execute(
        delete(AiConversation).where(
            or_(
                AiConversation.user_id.is_(None)
                & (
                    AiConversation.updated_at
                    < now - timedelta(days=settings.AI_RETENTION_DAYS_GUEST)
                ),
                AiConversation.updated_at < now - timedelta(days=settings.AI_RETENTION_DAYS_USER),
            )
        )
    )
    await db.commit()
    return result.rowcount or 0


async def index_stats(db: AsyncSession) -> dict[str, Any]:
    total, embedded, updated = (
        await db.execute(
            select(
                func.count(AiDocument.id),
                func.count(AiDocument.embedding_model),
                func.max(AiDocument.updated_at),
            )
        )
    ).one()
    return {"passages": total, "embedded": embedded, "last_updated": updated}
