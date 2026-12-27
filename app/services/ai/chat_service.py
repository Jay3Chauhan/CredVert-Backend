"""
The assistant's request flow:

    limits -> clean and redact -> guard -> wallet actions -> plan -> retrieve
        -> answer (cache, model, or catalog), checked line by line -> save

`prepare` does everything that can fail with a normal HTTP error. `stream` then only yields
events, so a streaming response never has to change its status code halfway.
"""

import asyncio
import hashlib
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.exceptions import NotFoundError, RateLimitError, ServiceUnavailableError
from app.core.redis_client import redis_service
from app.models.ai import AiConversation, AiMessage
from app.schemas.ai import (
    CardFactsResponse,
    ChatAnswer,
    ChatCard,
    ChatRequest,
    ChatSource,
    ConversationDetail,
    ConversationSummary,
    EarnRow,
    MessageResponse,
)
from app.schemas.ai_actions import (
    ActionDecision,
    ActionResult,
    ActionUpdate,
    ChatAction,
    WalletCardView,
)
from app.services.ai import actions, guard, prompts, retriever
from app.services.ai.catalog import (
    TYPICAL_MONTHLY_SPEND,
    CardFacts,
    CatalogSnapshot,
    Estimate,
    Filters,
    catalog_cache,
)
from app.services.ai.embeddings import embed_query
from app.services.ai.grounding import AnswerGate, Evidence
from app.services.ai.indexer import ANSWER_CACHE_PREFIX
from app.services.ai.llm import LLMUnavailable, llm_router
from app.services.ai.planner import Plan, make_plan
from app.services.ai.text import clean, inr, keywords, last4_of_card_number, normalize, redact

DISCLAIMER = (
    "Answers come from CredVert's card data and can be wrong or out of date. "
    "Check the bank's site before you apply."
)
STARTER_QUESTIONS = [
    "Which lifetime free card has lounge access?",
    "Best card for ₹10,000 a month on groceries?",
    "Compare HDFC Millennia and SBI Cashback",
    "What happens if I pay only the minimum due?",
]
GREETING = (
    "Hi! I can compare credit cards, find one for how you spend, and explain fees, lounge "
    "access, interest, and credit scores. What would you like to know?"
)
THANKS = "Happy to help. Ask me about any other card or spend."
_IST = timezone(timedelta(hours=5, minutes=30))
_HISTORY_MESSAGES = 6
_MIN_ANSWER_CHARS = 40
_PROMPT_LEAK = guard.PromptLeak(prompts.SYSTEM_PROMPT)
_MAX_LISTED = 5

Event = tuple[str, dict[str, Any]]


@dataclass(slots=True)
class Prepared:
    question: str
    user_id: Optional[int]
    conversation_id: str
    is_new: bool
    plan: Plan
    history: list[dict[str, str]] = field(default_factory=list)
    cards: list[ChatCard] = field(default_factory=list)
    sources: list[ChatSource] = field(default_factory=list)
    context: str = ""
    notes: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    needs_wallet: bool = False
    action: Optional[ChatAction] = None
    wallet: list[WalletCardView] = field(default_factory=list)
    updated_action: Optional[ActionUpdate] = None
    follow_up_cards: list[int] = field(default_factory=list)
    evidence: Optional[Evidence] = None
    held: set[int] = field(default_factory=set)  # catalog ids in the person's wallet
    basic_answer: str = ""
    cache_key: Optional[str] = None
    canned: bool = False  # basic_answer is the whole answer
    private: bool = False  # about the wallet, so later turns must not send it to a model
    started: float = field(default_factory=time.monotonic)


class ChatService:
    def __init__(self) -> None:
        self._background: set[asyncio.Task[Any]] = set()

    # --- Asking ----------------------------------------------------------------

    async def prepare(self, req: ChatRequest, user_id: Optional[int], client_ip: str) -> Prepared:
        if not settings.AI_ENABLED:
            raise ServiceUnavailableError("The assistant is switched off right now.")
        await self._check_limits(user_id, client_ip)

        raw = clean(req.message)
        question, removed = redact(raw)
        async with AsyncSessionLocal() as db:
            snapshot = await catalog_cache.get(db)
            conversation, earlier = await self._recent(db, req.conversation_id, user_id)
            last = next((m for m in reversed(earlier) if m.role == "assistant"), None)
            state = (last.payload or {}).get("state") if last else None
            focus = snapshot.by_id.get(req.card_id) if req.card_id else None
            p = Prepared(
                question=question,
                user_id=user_id,
                conversation_id=conversation.id if conversation else _new_id(),
                is_new=conversation is None,
                plan=Plan(),
                history=[
                    {"role": m.role, "content": m.content[:600]}
                    for m in earlier
                    if m.content and not (m.payload or {}).get("private")
                ],
            )
            last4 = last4_of_card_number(raw)
            if removed:
                kept = f" I kept only the last 4 digits, {last4}." if last4 else ""
                p.notices.append(
                    f"I removed personal details from your message.{kept} Never share card numbers, "
                    "CVV, or OTP in a chat."
                )
            if fixed := guard.reply_to(question):
                p.canned, p.basic_answer = True, fixed
                return p

            wallet = await actions.load_wallet(db, user_id, snapshot) if user_id else None
            p.held = {w.facts.id for w in wallet or []}
            if await self._act(db, p, snapshot, wallet, last, state, focus, last4):
                return p

            plan = p.plan = make_plan(question, snapshot, state, focus)
            if plan.intent in ("greeting", "thanks"):
                p.canned = True
                p.basic_answer = GREETING if plan.intent == "greeting" else THANKS
                return p
            own = self._own_cards(req, p, wallet)
            if plan.wants_wallet and not own:
                p.canned = p.private = True
                return p

        # The question's vector needs an outside call, so no database connection is held.
        # Named cards and filtered lists are already exact, and skip it to save quota.
        needs_meaning = (plan.intent == "general" or plan.explain) and not p.private
        vector = await embed_query(question) if needs_meaning else None

        async with AsyncSessionLocal() as db:
            await self._gather(db, p, snapshot, vector, own)
        if p.private:
            p.canned = True
        elif not p.history and own is None and not req.card_id:
            digest = hashlib.sha256(normalize(question).encode()).hexdigest()[:32]
            p.cache_key = f"{ANSWER_CACHE_PREFIX}{digest}"
        return p

    async def _act(
        self,
        db: AsyncSession,
        p: Prepared,
        snapshot: CatalogSnapshot,
        wallet: Optional[list[actions.WalletCard]],
        last: Optional[AiMessage],
        state: Optional[dict[str, Any]],
        focus: Optional[CardFacts],
        last4: Optional[str],
    ) -> bool:
        """Handles wallet requests. They never reach a language model."""
        stored = (last.payload or {}).get("action") if last else None
        outcome = actions.CommandReader(
            p.question,
            snapshot=snapshot,
            wallet=wallet,
            pending=ChatAction.model_validate(stored) if stored else None,
            earlier=(state or {}).get("cards"),
            focus=focus,
            card_number_last4=last4,
        ).read()
        if outcome is None:
            return False
        p.canned = p.private = True
        p.basic_answer, p.action, p.wallet = outcome.text, outcome.action, outcome.wallet
        p.follow_up_cards = [c.id for c in outcome.cards]
        status = outcome.earlier
        if outcome.confirm and last and p.user_id:
            done = await actions.apply(db, last.id, p.user_id)
            p.basic_answer, status = actions.done_text(done), "done"
        elif status and last:
            last.payload = {**last.payload, "action": {**(stored or {}), "status": status}}
            await db.commit()
        if status and last:
            p.updated_action = ActionUpdate(message_id=last.id, status=status)
        return True

    async def decide(
        self,
        db: AsyncSession,
        conversation_id: str,
        message_id: int,
        user_id: int,
        decision: ActionDecision,
    ) -> ActionResult:
        """The confirm and cancel buttons under a proposed change."""
        await self._open(db, conversation_id, user_id)
        message = await db.get(AiMessage, message_id)
        if not message or message.conversation_id != conversation_id:
            raise NotFoundError("There is nothing to confirm here.")
        if decision.decision == "confirm":
            done = await actions.apply(db, message_id, user_id, decision.items or None)
            return ActionResult(action=done, message=actions.done_text(done))
        stored = (message.payload or {}).get("action")
        if not stored or stored["status"] == "done":
            raise NotFoundError("There is nothing to cancel here.")
        message.payload = {**message.payload, "action": {**stored, "status": "cancelled"}}
        await db.commit()
        return ActionResult(
            action=ChatAction.model_validate(message.payload["action"]),
            message="Okay, I have not changed anything.",
        )

    async def ask(self, p: Prepared) -> ChatAnswer:
        """Runs the stream to the end and returns one object."""
        parts: list[str] = []
        done: dict[str, Any] = {}
        async for name, data in self.stream(p):
            if name == "delta":
                parts.append(data["text"])
            elif name == "done":
                done = data
        return ChatAnswer(
            conversation_id=p.conversation_id,
            answer="".join(parts),
            cards=p.cards,
            sources=p.sources,
            needs_wallet=p.needs_wallet,
            action=p.action,
            wallet=p.wallet,
            updated_action=p.updated_action,
            **done,
        )

    async def stream(self, p: Prepared) -> AsyncIterator[Event]:
        """Yields `meta`, then `delta` events, then `done`."""
        yield (
            "meta",
            {
                "conversation_id": p.conversation_id,
                "cards": [c.model_dump() for c in p.cards],
                "sources": [s.model_dump() for s in p.sources],
                "needs_wallet": p.needs_wallet,
                "action": p.action.model_dump() if p.action else None,
                "wallet": [w.model_dump() for w in p.wallet],
                "updated_action": p.updated_action.model_dump() if p.updated_action else None,
            },
        )
        parts: list[str] = []
        mode, model, truncated = "basic", None, False
        gate: Optional[AnswerGate] = None
        try:
            if not p.canned:
                if p.cache_key and (cached := await redis_service.get_json(p.cache_key)):
                    mode, model = "cached", cached["model"]
                    parts.append(cached["answer"])
                    yield "delta", {"text": cached["answer"]}
                elif await self._may_call_model():
                    messages = prompts.build_messages(
                        p.question, p.history, p.context, p.notes, datetime.now(_IST).date()
                    )
                    gate = await self._gate(p)
                    try:
                        async for chunk in llm_router.stream(messages):
                            mode, model = "llm", chunk.model
                            truncated = truncated or chunk.truncated
                            if text := gate.feed(chunk.text):
                                parts.append(text)
                                yield "delta", {"text": text}
                        if text := gate.close(cut_short=truncated):
                            parts.append(text)
                            yield "delta", {"text": text}
                    except LLMUnavailable:
                        logger.warning("No language model available. Answering from the catalog.")
            # Nothing usable came back, or most of it failed the checks.
            if len("".join(parts).strip()) < _MIN_ANSWER_CHARS and mode != "cached":
                lead = "\n\n" if "".join(parts).strip() else ""
                if mode != "llm" or (gate and gate.withheld) or truncated or not lead:
                    mode, model, truncated = "basic", None, False
                    parts.append(lead + p.basic_answer)
                    yield "delta", {"text": lead + p.basic_answer}
        except (asyncio.CancelledError, GeneratorExit):
            # The reader pressed stop. Keep what they saw, so a follow-up still makes sense.
            if parts:
                self._save_later(p, "".join(parts), model)
            raise

        answer = "".join(parts)
        notices = list(p.notices)
        if truncated:
            notices.append("This answer was cut short. Ask again for the rest.")
        withheld = [f"{reason}: {text}" for reason, text in gate.withheld] if gate else []
        if withheld:
            logger.warning(f"AI lines withheld for {p.question!r}: {withheld}")
            reasons = [reason for reason, _ in gate.withheld]
            unmatched = sum(reason in ("figure", "card") for reason in reasons)
            if "action" in reasons:
                notices.append("Nothing was changed in your wallet.")
            elif mode == "llm" and unmatched:
                count = "1 line" if unmatched == 1 else f"{unmatched} lines"
                notices.append(f"I left out {count} that I could not match to our card data.")
        elif mode == "llm" and p.cache_key and not truncated:
            await redis_service.set_json(
                p.cache_key,
                {"answer": answer, "model": model},
                ttl_seconds=settings.AI_ANSWER_CACHE_TTL_SECONDS,
            )
        done = {
            "mode": mode,
            "cited": prompts.cited_numbers(answer, len(p.sources)),
            "suggestions": [
                s for s in self._suggestions(p) if normalize(s) != normalize(p.question)
            ],
            "notices": notices,
        }
        done["message_id"] = await self._save(p, answer, model, done, withheld)
        yield "done", done

    # --- Limits ----------------------------------------------------------------

    async def _check_limits(self, user_id: Optional[int], client_ip: str) -> None:
        who = (
            f"u{user_id}" if user_id else f"g{hashlib.sha256(client_ip.encode()).hexdigest()[:16]}"
        )
        minute = await redis_service.increment(f"ai:rl:{who}:{int(time.time() // 60)}", 70)
        if minute > settings.AI_RATE_LIMIT_PER_MINUTE:
            raise RateLimitError(
                "You are asking very quickly. Please wait a minute.", {"retry_after_seconds": 60}
            )
        limit = settings.AI_DAILY_LIMIT_USER if user_id else settings.AI_DAILY_LIMIT_GUEST
        if await redis_service.increment(f"ai:day:{who}:{_today()}", 90_000) > limit:
            tail = "" if user_id else " Sign in to ask more."
            now = datetime.now(_IST)
            midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            raise RateLimitError(
                f"You have reached today's limit of {limit} questions.{tail}",
                {"retry_after_seconds": int((midnight - now).total_seconds())},
            )

    async def _may_call_model(self) -> bool:
        if not llm_router.available():
            return False
        used = await redis_service.increment(_llm_counter(), 90_000)
        return used <= settings.AI_GLOBAL_DAILY_LLM_LIMIT

    async def llm_calls_today(self) -> int:
        return int(await redis_service.get_json(_llm_counter()) or 0)

    # --- Gathering facts ---------------------------------------------------------

    @staticmethod
    def _own_cards(
        req: ChatRequest, p: Prepared, wallet: Optional[list[actions.WalletCard]]
    ) -> Optional[list[CardFacts]]:
        """
        The cards for a question about the wallet, or None for any other question.

        Without permission the answer still comes, but from code: nothing about the wallet is
        sent out. With permission the model sees card names only. Nicknames, digits, and dates
        never leave the server.
        """
        if not p.plan.wants_wallet:
            return None
        if wallet is None:
            p.basic_answer = "Sign in and add your cards to get answers about your own wallet."
            return []
        if not wallet:
            p.basic_answer = "Your wallet is empty. To add a card, say “Add HDFC Millennia ending 1234, due on the 5th”."
            return []
        cards = list({w.facts.id: w.facts for w in wallet}.values())
        needs = replace(p.plan.filters, category=None, income=None)
        fitting = [c for c in cards if CatalogSnapshot.matches(c, needs)]
        if not fitting:
            p.basic_answer = f"None of the cards in your wallet matches: {_describe(needs)}."
            return []
        if not req.use_wallet or not llm_router.available():
            p.private = True
            p.needs_wallet = llm_router.configured() and not req.use_wallet
        return fitting

    async def _gate(self, p: Prepared) -> AnswerGate:
        async with AsyncSessionLocal() as db:
            snapshot = await catalog_cache.get(db)
        assert p.evidence is not None
        return AnswerGate(p.evidence, snapshot, _PROMPT_LEAK)

    async def _gather(
        self,
        db: AsyncSession,
        p: Prepared,
        snapshot: CatalogSnapshot,
        vector: Optional[list[float]],
        wallet: Optional[list[CardFacts]],
    ) -> None:
        plan = p.plan
        texts: list[str] = []

        def add(title: str, kind: str, body: str, slug: Optional[str], url: Optional[str]) -> None:
            p.sources.append(
                ChatSource(n=len(p.sources) + 1, title=title, type=kind, card_slug=slug, url=url)
            )
            texts.append(body)

        ranked: list[tuple[CardFacts, Estimate]] = []
        if wallet and not plan.cards:
            ranked = [(c, self._estimate(snapshot, c, plan)) for c in wallet]
            ranked.sort(key=lambda r: r[1].rate or 0, reverse=True)
            ranked = ranked[: _MAX_LISTED + 3]
            p.notes.append("These are the cards the person already holds, best first.")
        elif plan.cards:
            ranked = [(c, self._estimate(snapshot, c, plan)) for c in plan.cards]
        elif plan.intent == "list":
            ranked = snapshot.search(
                plan.filters,
                limit=_MAX_LISTED,
                words=plan.words,
                amount=plan.amount,
                monthly=plan.monthly,
            )
            if ranked:
                p.notes.append(
                    f"The card sources match these needs and are listed best first: "
                    f"{_describe(plan.filters)}. Order: {_ranking(plan)}. Recommend the first one "
                    "unless the question gives a reason to prefer another."
                )
            else:
                p.notes.append(f"No card in our data matches: {_describe(plan.filters)}.")

        by_slug = {c.slug: c for c in snapshot.cards}
        related: list[tuple[CardFacts, Estimate]] = []
        detailed = bool(plan.cards)
        passages = (
            await retriever.passages_for_cards(db, [c.id for c, _ in ranked]) if detailed else {}
        )
        share = prompts.MAX_CONTEXT_CHARS * 3 // 4 // max(len(ranked), 1)
        for card, estimate in ranked:
            if detailed:
                body = "\n".join(h.content for h in passages.get(card.id, []))
                body = body or prompts.card_line(card, estimate, plan)
                if len(body) > share:
                    body = body[:share].rsplit("\n", 1)[0]
                if plan.filters.category or plan.amount:
                    body = (
                        f"For this question: {prompts.estimate_text(card, estimate, plan)}\n{body}"
                    )
                if plan.amount and plan.filters.category in ("International", "Travel"):
                    if cost := prompts.forex_cost_text(card, plan.amount):
                        body = f"{cost}\n{body}"
            else:
                body = prompts.card_line(card, estimate, plan)
            add(card.name, "card", body, card.slug, None)

        # The "[card_number removed]" labels are not what the person asked about.
        question = re.sub(r"\[\w+ removed\]", " ", p.question)
        hits = await retriever.search(
            db,
            question,
            vector,
            guides=2 if ranked else 4,
            # Loose card matches help open questions such as "cards with golf benefits".
            cards=0 if ranked or plan.explain else 10 if plan.wants_list else 3,
        )
        terms = keywords(question)
        for h in hits:
            card = snapshot.by_id.get(h.card_id) if h.card_id else None
            if not retriever.is_relevant(h, terms):
                continue
            if card:
                # One entry per card family, and only cards people can still get.
                if not card.issuing or card.family in {c.family for c, _ in related}:
                    continue
                if len(related) == _MAX_LISTED - 1:
                    continue
                related.append((card, self._estimate(snapshot, card, plan)))
            add(h.title, h.source_type, h.content, card.slug if card else None, h.source_url)

        p.cards = [
            self._chat_card(c, e, plan)
            for c, e in (ranked or (related if plan.wants_list else []))[:_MAX_LISTED]
        ]
        p.context, used = prompts.source_block([s.model_dump() for s in p.sources], texts)
        past = " ".join(h["content"] for h in p.history)
        p.evidence = Evidence(
            texts=used,
            cards={
                s.n: c
                for s in p.sources
                if s.card_slug and s.n in used and (c := by_slug.get(s.card_slug))
            },
            known=[*snapshot.find_cards(p.question, limit=8), *snapshot.find_cards(past, limit=8)],
            # Earlier answers went through the same check, so their figures may be repeated.
            shared=" ".join([*p.notes, past]),
            question=p.question,
            links={s.url for s in p.sources if s.url},
        )
        p.basic_answer = self._basic_answer(p, ranked, bool(wallet), hits)

    @staticmethod
    def _estimate(snapshot: CatalogSnapshot, card: CardFacts, plan: Plan) -> Estimate:
        category = plan.filters.category
        return snapshot.estimate(
            card, None if category == "International" else category, plan.words
        )

    @staticmethod
    def _chat_card(card: CardFacts, estimate: Estimate, plan: Plan) -> ChatCard:
        reward = estimate.reward_on(plan.amount)
        return ChatCard(
            id=card.id,
            slug=card.slug,
            name=card.name,
            bank=card.bank,
            image_url=card.image,
            network=card.network,
            joining_fee=card.joining_fee,
            renewal_fee=card.renewal_fee,
            lifetime_free=card.lifetime_free,
            rate_percent=estimate.rate,
            rate_label=estimate.label,
            rate_is_estimate=not estimate.is_exact,
            rate_up_to=estimate.up_to,
            estimated_reward=round(reward, 2) if reward else None,
        )

    def _basic_answer(
        self,
        p: Prepared,
        ranked: list[tuple[CardFacts, Estimate]],
        from_wallet: bool,
        hits: list[retriever.Hit],
    ) -> str:
        """A useful reply without a language model."""
        plan = p.plan
        number_of = {s.card_slug: s.n for s in p.sources if s.type == "card"}
        if ranked:
            lead = (
                "From your wallet, best first:"
                if from_wallet and not plan.cards
                else "Here is what our data says:"
                if plan.cards
                else f"Top matches for {_describe(plan.filters)}:"
            )
            lines = []
            for card, estimate in ranked[:_MAX_LISTED]:
                line = prompts.card_line(card, estimate, plan, brief=True).removeprefix(
                    f"{card.name} ({card.bank}) "
                )
                lines.append(f"- **{card.name}**: {line} [{number_of[card.slug]}]")
            return "\n".join([lead, *lines, "", self._footnote(ranked, plan)])
        if plan.intent == "list":
            return (
                f"No card in our data matches {_describe(plan.filters)}. "
                "Try a higher fee limit or fewer conditions."
            )
        guides = [s for s in p.sources if s.type == "guide"]
        if guides:
            best = guides[0]
            body = next(h.content for h in hits if h.title == best.title)
            return f"**{best.title}**\n\n{body} [{best.n}]"
        if cards := [s for s in p.sources if s.type == "card"]:
            names = "\n".join(f"- {s.title} [{s.n}]" for s in cards)
            return f"These entries in our data look related:\n{names}"
        return (
            "I could not find that in our card data. Try a card name, such as HDFC Millennia, "
            "or a need, such as a lifetime free card for groceries."
        )

    @staticmethod
    def _footnote(ranked: list[tuple[CardFacts, Estimate]], plan: Plan) -> str:
        note = "Reward figures are estimates."
        if plan.intent == "list" and not plan.cards:
            note += f" Order: {_ranking(plan)}."
        if any(card.earn_hidden for card, _ in ranked):
            note += " Some cards have more earn rates than our data lists."
        return note

    @staticmethod
    def _suggestions(p: Prepared) -> list[str]:
        plan = p.plan
        if p.action:
            return []  # The buttons on the form are the next step.
        if p.wallet or p.updated_action:
            return ["When is my next payment due?", "Which of my cards is best for groceries?"]
        if p.canned and not p.private:
            return starters(p.user_id is not None, bool(p.held))[:3]
        if plan.wants_wallet:
            return ["Which of my cards is best for travel?", "Do my cards have lounge access?"]
        if len(plan.cards) == 1:
            card = plan.cards[0]
            ideas = [
                f"Does {card.name} have lounge access?",
                f"What does {card.name} not earn rewards on?",
            ]
            if p.user_id and card.id not in p.held:
                ideas += ["Add it to my wallet", "Save it for later"]
            return ideas
        if len(plan.cards) > 1:
            return [
                "Which has better lounge access?",
                "Which is cheaper to use abroad?",
                "Which is better for travel?",
            ]
        if plan.intent == "list" and p.cards:
            ideas = [f"Tell me more about {p.cards[0].name}"]
            if not plan.filters.lifetime_free:
                ideas.append("Show only lifetime free ones")
            if not plan.filters.lounge:
                ideas.append("Only the ones with lounge access")
            return ideas
        return starters(p.user_id is not None, bool(p.held))[:3]

    # --- Saving ------------------------------------------------------------------

    async def _open(
        self, db: AsyncSession, conversation_id: Optional[str], user_id: Optional[int]
    ) -> Optional[AiConversation]:
        if not conversation_id:
            return None
        found = await db.scalar(
            select(AiConversation)
            .options(selectinload(AiConversation.messages))
            .where(AiConversation.id == conversation_id)
        )
        self._check_owner(found, user_id)
        return found

    async def _recent(
        self, db: AsyncSession, conversation_id: Optional[str], user_id: Optional[int]
    ) -> tuple[Optional[AiConversation], list[AiMessage]]:
        """The conversation and its last few messages, oldest first."""
        if not conversation_id:
            return None, []
        found = await db.get(AiConversation, conversation_id)
        self._check_owner(found, user_id)
        rows = await db.scalars(
            select(AiMessage)
            .where(AiMessage.conversation_id == conversation_id)
            .order_by(AiMessage.id.desc())
            .limit(_HISTORY_MESSAGES)
        )
        return found, list(rows)[::-1]

    @staticmethod
    def _check_owner(found: Optional[AiConversation], user_id: Optional[int]) -> None:
        # A guest chat may be continued after signing in. Anyone else's looks missing.
        if not found or found.user_id not in (None, user_id):
            raise NotFoundError("This chat was not found or has expired.")

    def _save_later(self, p: Prepared, answer: str, model: Optional[str]) -> None:
        task = asyncio.create_task(self._save(p, answer, model, {"stopped": True}, []))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _save(
        self,
        p: Prepared,
        answer: str,
        model: Optional[str],
        done: dict[str, Any],
        withheld: list[str],
    ) -> Optional[int]:
        """Saves both messages together. A failure here must not lose the answer on screen."""
        payload = {
            **done,
            "cards": [c.model_dump() for c in p.cards],
            "sources": [s.model_dump() for s in p.sources],
            "withheld": withheld,
            "needs_wallet": p.needs_wallet,
            "action": p.action.model_dump() if p.action else None,
            "wallet": [w.model_dump() for w in p.wallet],
            "private": p.private,
            "state": p.plan.to_state(p.follow_up_cards or [c.id for c in p.cards]),
        }
        try:
            async with AsyncSessionLocal() as db:
                conversation = None if p.is_new else await db.get(AiConversation, p.conversation_id)
                if conversation is None:
                    if not p.is_new:
                        return None  # Deleted while the answer was being written.
                    conversation = AiConversation(id=p.conversation_id, title=_title(p.question))
                    db.add(conversation)
                if p.user_id:
                    conversation.user_id = p.user_id
                conversation.updated_at = datetime.now(timezone.utc)
                await db.flush()
                reply = AiMessage(
                    conversation_id=p.conversation_id,
                    role="assistant",
                    content=answer,
                    payload=payload,
                    model=model,
                    latency_ms=int((time.monotonic() - p.started) * 1000),
                )
                db.add(
                    AiMessage(
                        conversation_id=p.conversation_id,
                        role="user",
                        content=p.question,
                        payload={"private": p.private},
                    )
                )
                await db.flush()
                db.add(reply)
                await db.commit()
                return reply.id
        except Exception:
            logger.exception("Could not save the AI conversation.")
            return None

    # --- History -----------------------------------------------------------------

    async def list_conversations(
        self, db: AsyncSession, user_id: int, limit: int
    ) -> list[ConversationSummary]:
        rows = await db.scalars(
            select(AiConversation)
            .where(AiConversation.user_id == user_id)
            .order_by(AiConversation.updated_at.desc())
            .limit(limit)
        )
        return [ConversationSummary.model_validate(r) for r in rows]

    async def get_conversation(
        self, db: AsyncSession, conversation_id: str, user_id: Optional[int]
    ) -> ConversationDetail:
        found = await self._open(db, conversation_id, user_id)
        assert found is not None
        summary = ConversationSummary.model_validate(found)
        return ConversationDetail(
            **summary.model_dump(),
            messages=[
                MessageResponse(
                    id=m.id,
                    role=m.role,
                    content=m.content,
                    created_at=m.created_at,
                    rating=m.rating,
                    **{
                        k: m.payload[k]
                        for k in (
                            "cards",
                            "sources",
                            "cited",
                            "suggestions",
                            "notices",
                            "needs_wallet",
                            "action",
                            "wallet",
                        )
                        if k in (m.payload or {})
                    },
                )
                for m in found.messages
            ],
        )

    async def delete_conversation(
        self, db: AsyncSession, conversation_id: str, user_id: Optional[int]
    ) -> None:
        await db.delete(await self._open(db, conversation_id, user_id))
        await db.commit()

    async def rate(
        self,
        db: AsyncSession,
        message_id: int,
        conversation_id: str,
        user_id: Optional[int],
        rating: int,
        comment: Optional[str],
    ) -> None:
        # Message ids can be guessed. The conversation id is what proves access.
        conversation = await self._open(db, conversation_id, user_id)
        message = next(
            (m for m in conversation.messages if m.id == message_id and m.role == "assistant"), None
        )
        if not message:
            raise NotFoundError("That reply was not found.")
        message.rating = rating
        message.feedback = redact(comment)[0] if comment else None
        await db.commit()

    async def card_facts(self, db: AsyncSession, slug: str) -> CardFactsResponse:
        snapshot = await catalog_cache.get(db)
        card = next((c for c in snapshot.cards if c.slug == slug), None)
        if card is None:
            raise NotFoundError("That card is not in our catalog.")
        rows = []
        for row in card.earn_rows:
            estimate = snapshot.row_estimate(card, row, "category")
            rows.append(
                EarnRow(
                    name=row["name"],
                    earns=estimate.label.removeprefix(f"{row['name']}: "),
                    percent=estimate.rate,
                    is_estimate=not estimate.is_exact,
                    cap=row["cap"],
                )
            )
        return CardFactsResponse(
            card=self._chat_card(card, snapshot.estimate(card, None), Plan()),
            overview=card.overview,
            best_suited=card.best_suited,
            waiver_spend=card.waiver_spend,
            forex_percent=card.forex,
            interest_percent=card.apr,
            lounges=[
                name.replace("_", " ").capitalize() for name in card.lounges if "LOUNGE" in name
            ],
            salary_income=card.salary_income,
            min_score=card.min_score,
            needs_deposit=card.is_fd,
            open_to_new_applicants=card.issuing,
            earn=rows,
            earn_hidden=card.earn_hidden,
            exclusions=card.exclusions,
        )

    async def wallet(self, db: AsyncSession, user_id: int) -> list[WalletCardView]:
        rows = await actions.load_wallet(db, user_id, await catalog_cache.get(db))
        return [actions.view(w) for w in rows]

    async def rating_counts(self, db: AsyncSession) -> tuple[int, int]:
        rows = await db.execute(
            select(AiMessage.rating, func.count())
            .where(AiMessage.rating.is_not(None))
            .group_by(AiMessage.rating)
        )
        counts = {rating: count for rating, count in rows}
        return counts.get(1, 0), counts.get(-1, 0)


def starters(signed_in: bool, has_cards: bool) -> list[str]:
    """First questions that fit the person."""
    if has_cards:
        return [
            "Which of my cards is best for groceries?",
            "When is my next payment due?",
            "What cards do I have?",
            "Which lifetime free card has lounge access?",
        ]
    if signed_in:
        return ["Add HDFC Millennia to my wallet", *STARTER_QUESTIONS[:3]]
    return STARTER_QUESTIONS


def _new_id() -> str:
    return str(uuid.uuid4())


def _today() -> str:
    return datetime.now(_IST).strftime("%Y%m%d")


def _llm_counter() -> str:
    return f"ai:llm:{_today()}"


def _title(question: str) -> str:
    flat = " ".join(question.split())
    return flat if len(flat) <= 60 else flat[:60].rsplit(" ", 1)[0] + "…"


def _ranking(plan: Plan) -> str:
    """How the list was ordered, so the answer can be honest about it."""
    first = "lowest forex markup, then " if plan.filters.low_forex else ""
    if plan.amount and not plan.monthly:
        return f"{first}rewards on {inr(plan.amount)} minus the renewal fee"
    spend = plan.amount or TYPICAL_MONTHLY_SPEND
    return f"{first}yearly rewards after caps on {inr(spend)} a month, minus the fee"


def _describe(f: Filters) -> str:
    """Filters in words, so a reader can see how the question was understood."""
    parts = []
    if f.lifetime_free:
        parts.append("lifetime free")
    if f.fd:
        parts.append("FD-backed")
    if f.business:
        parts.append("business")
    if f.network:
        parts.append(f.network.replace("_", " ").title())
    if f.bank_slugs:
        parts.append(" or ".join(s.replace("-", " ").upper() for s in f.bank_slugs))
    if f.category:
        parts.append(f"{f.category.lower() if f.category != 'UPI' else 'UPI'} spends")
    if f.max_fee is not None:
        parts.append(f"renewal fee up to {inr(f.max_fee)}")
    if f.lounge:
        parts.append("lounge access" if f.lounge == "any" else f"{f.lounge.lower()} lounge access")
    if f.perk:
        parts.append(f"{f.perk.replace('_', ' ').lower()} offers")
    if f.low_forex:
        parts.append("low forex markup")
    if f.income:
        parts.append(f"yearly income of {inr(f.income)}")
    return ", ".join(parts) or "everyday use"


chat_service = ChatService()
