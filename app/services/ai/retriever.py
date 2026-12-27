"""
Hybrid search: meaning (pgvector) and words (Postgres full-text), merged by rank.

Both searches and the merge run in one SQL statement, so Neon is called once.
"""

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai import AiDocument, to_vector_literal
from app.services.ai.text import keywords


@dataclass(slots=True)
class Hit:
    id: int
    source_type: str
    section: str
    card_id: Optional[int]
    title: str
    content: str
    source_url: Optional[str]
    distance: Optional[float] = None  # 0 is the same meaning. None if not embedded yet.


# Measured on real questions: passages that answer score below 0.30, and the nearest passages to
# nonsense or off-topic questions score above 0.35.
_MAX_DISTANCE = 0.33


_COLUMNS = (
    AiDocument.id,
    AiDocument.source_type,
    AiDocument.section,
    AiDocument.card_id,
    AiDocument.title,
    AiDocument.content,
    AiDocument.source_url,
)

# Reciprocal rank fusion with the usual constant of 60. Guides and cards are ranked apart
# so that 1,700 card passages cannot crowd out 50 guides.
_HYBRID = text(
    """
    WITH vec AS (
        SELECT id, r FROM (
            SELECT id, row_number() OVER (
                PARTITION BY source_type ORDER BY embedding <=> CAST(:vector AS vector)
            ) AS r
            FROM ai_documents
            WHERE CAST(:vector AS text) IS NOT NULL AND embedding_model = :model
        ) v WHERE r <= 15
    ),
    words AS (
        SELECT id, r FROM (
            SELECT d.id, row_number() OVER (
                PARTITION BY d.source_type ORDER BY ts_rank_cd(d.tsv, q, 1) DESC, d.id
            ) AS r
            FROM ai_documents d, to_tsquery('english', :terms) q
            WHERE d.tsv @@ q
        ) w WHERE r <= 15
    ),
    ranked AS (
        SELECT id, sum(1.0 / (60 + r)) AS score
        FROM (SELECT * FROM vec UNION ALL SELECT * FROM words) hits GROUP BY id
    )
    SELECT id, source_type, section, card_id, title, content, source_url, distance FROM (
        SELECT d.*,
            CASE WHEN d.embedding_model = :model
                THEN d.embedding <=> CAST(:vector AS vector) END AS distance,
            row_number() OVER (PARTITION BY d.source_type ORDER BY ranked.score DESC, d.id) AS place
        FROM ranked JOIN ai_documents d ON d.id = ranked.id
    ) merged
    WHERE place <= CASE source_type WHEN 'guide' THEN CAST(:guides AS int) ELSE CAST(:cards AS int) END
    ORDER BY source_type DESC, place
    """
)


async def search(
    db: AsyncSession, question: str, vector: Optional[list[float]], guides: int = 3, cards: int = 3
) -> list[Hit]:
    terms = keywords(question)[:16]
    if not terms and vector is None:
        return []
    if db.get_bind().dialect.name != "postgresql":
        return await _simple_search(db, terms, guides, cards)
    rows = await db.execute(
        _HYBRID,
        {
            "vector": to_vector_literal(vector) if vector else None,
            "model": settings.AI_EMBEDDING_MODEL,
            "terms": " | ".join(terms),
            "guides": guides,
            "cards": cards,
        },
    )
    return [Hit(*row) for row in rows]


async def _simple_search(db: AsyncSession, terms: list[str], guides: int, cards: int) -> list[Hit]:
    """Keyword counting for SQLite, which local development uses."""
    if not terms:
        return []
    match = or_(*(c.ilike(f"%{t}%") for t in terms for c in (AiDocument.title, AiDocument.content)))
    hits = [Hit(*row) for row in await db.execute(select(*_COLUMNS).where(match).limit(400))]
    hits.sort(key=lambda h: coverage(terms, h, title_weight=3), reverse=True)
    return [h for h in hits if h.source_type == "guide"][:guides] + [
        h for h in hits if h.source_type == "card"
    ][:cards]


def is_relevant(hit: Hit, terms: list[str]) -> bool:
    """Whether a passage is about the question, not just the least bad match."""
    if hit.distance is not None:
        return hit.distance <= _MAX_DISTANCE
    return coverage(terms, hit) >= 0.5


def coverage(terms: list[str], hit: Hit, title_weight: int = 1) -> float:
    """Share of the question's words found in a passage. Compares word stems roughly."""
    if not terms:
        return 0.0
    title, body = hit.title.lower(), hit.content.lower()
    score = sum(title_weight if t[:6] in title else 1 if t[:6] in body else 0 for t in terms)
    return score / len(terms)


async def passages_for_cards(db: AsyncSession, card_ids: list[int]) -> dict[int, list[Hit]]:
    result: dict[int, list[Hit]] = {}
    if card_ids:
        stmt = (
            select(*_COLUMNS)
            .where(AiDocument.card_id.in_(card_ids))
            .order_by(AiDocument.section.desc())  # rewards before perks
        )
        for row in await db.execute(stmt):
            result.setdefault(row.card_id, []).append(Hit(*row))
    return result
