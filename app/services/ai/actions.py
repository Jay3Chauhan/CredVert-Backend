"""
Wallet and shortlist changes by chat: "add my HDFC Millennia ending 1234, due on the 5th".

The language model takes no part. Code reads the request and proposes a change, and nothing is
saved until the person confirms. So a prompt injection or a misread sentence can at worst show
a form that the person closes.
"""

import re
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, ConflictError, NotFoundError, ValidationError
from app.models.ai import AiMessage
from app.models.user_card import UserCard
from app.schemas.ai_actions import (
    ActionCard,
    ActionChoice,
    ActionItem,
    ActionStatus,
    ChatAction,
    WalletCardView,
    WalletFields,
)
from app.schemas.user_card import AddUserCardRequest, UpdateUserCardRequest
from app.services.ai.catalog import GST, NETWORK_WORDS, CardFacts, CatalogSnapshot
from app.services.ai.text import STOPWORDS, inr, normalize, tokens
from app.services.billing import days_until_day_of_month

_MAX_ITEMS = 6
_MAX_OPTIONS = 8

# --- Details ---------------------------------------------------------------------

_DAY = (
    r"(?<![\d₹.,/])(\d{1,2})(?:st|nd|rd|th)?"
    r"(?![\d%/]|[.,]\d|\s*(?:k|l|lakhs?|percent|days?|months?|years?|cards?)\b)"
)
_LAST4 = re.compile(
    r"(?:\b(?:ending|ends|end)\b(?:\s+(?:in|with|is|digits?|number))*\s*:?\s*"
    r"|\blast\s*(?:4|four)\b(?:\s*digits?)?(?:\s+(?:is|are|as|to|with))?\s*:?-?\s*"
    r"|(?:x{2,}|\*{2,}|•{2,})[\s-]*)(\d{4})\b",
    re.IGNORECASE,
)
_NICKNAME = re.compile(
    r"\b(?:nick\s?name(?:d)?|call(?:ed)?\s+it|name\s+it|named|rename\s+(?:it|this|that)|label(?:led)?)\b"
    r"(?:\s+(?:is|as|to))?\s*:?\s*[\"'“‘]?([^\W\d_][\w &'-]{0,38}?)[\"'”’]?"
    r"(?=\s*(?:$|[,.;!]|\b(?:and|with|ending|due|statement|bill|last)\b))",
    re.IGNORECASE,
)
_DUE_WORDS = r"(?:due|pay(?:ment)?|pay by|last date|remind(?:er)?)"
_DUE = re.compile(rf"\b{_DUE_WORDS}\b[^\d\n]{{0,32}}?{_DAY}", re.IGNORECASE)
_DUE_AFTER = re.compile(
    rf"{_DAY}\s*(?:tarikh|tareekh|of every month)?[^\d\n]{{0,14}}\bdue\b", re.IGNORECASE
)
_STATEMENT = re.compile(
    rf"\b(?:statement|bill(?:ing|s|ed)?|generate[sd]?|cycle)\b[^\d\n]{{0,32}}?{_DAY}", re.IGNORECASE
)
_MONTH_NAMES = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_ANNIVERSARY = re.compile(
    rf"\b(?:anniversary|renew(?:s|al)?)\b[^\n\d]{{0,20}}?\b({'|'.join(_MONTH_NAMES)})[a-z]*\b",
    re.IGNORECASE,
)

# --- Intent ----------------------------------------------------------------------

_POLITE = re.compile(
    r"^(?:please |pls |plz |hey |ok(?:ay)? )*(?:(?:can|could|will|would) (?:you|u|i|we)(?: please| pls)?"
    r"|i (?:want|need|would like|d like) (?:you )?to|i wanna|let ?s|how (?:do|can) i|help me(?: to)?)\b"
)
_ASKS = re.compile(
    r"^(?:which|what|whats|how|should|can|could|is|are|do|does|did|why|when|where|who|will|would|kya|kaise"
    r"|konsa|kaunsa|kab)\b|\b(?:which|konsa|kaunsa|better|best|worth|vs|versus|compare|suggest|recommend)\b"
)
_ADD_ON = re.compile(r"\badd ?on\b")
_ADD = re.compile(
    r"\b(?:add|include|register|link|store|enter|jod(?:o|na|do|dena|dijiye)?|daal(?:o|na|do|dena)?|dal(?:o|do))\b"
)
_SAVE = re.compile(r"\b(?:save|put|keep)\b")
_REMOVE = re.compile(
    r"\b(?:remove|delete|unsave|drop|erase|hata(?:o|na|do|dena)?|nikal(?:o|na|do)?)\b"
)
_UPDATE = re.compile(r"\b(?:change|update|set|edit|correct|modify|rename|fix|badal(?:o|na|do)?)\b")
_OWN = re.compile(
    r"^(?:(?:hi|hey|ok|yes|so) )?(?:(?:i|we) (?:already |also |currently |now )*(?:have|own|hold|use|got|carry)"
    r"|i ve(?: got)?|(?:my|mera|mere) (?:credit )?cards? (?:is|are|hai|hain)|mere paas|mere pass)\b"
)
# "I have a question about Infinia" is not "I have Infinia".
_NOT_OWN = re.compile(
    r"\b(?:question|doubt|query|issue|problem|heard|want|need|apply|applied|pending|to pay|no|not|don t|never"
    r"|lost|closed|used to|spend|nahi)\b"
)
_WALLET_WORD = re.compile(r"\b(?:wallet|my (?:credit )?cards?|my list|portfolio|mere cards?)\b")
_SHORTLIST = re.compile(
    r"\b(?:short ?list|wish ?list|bookmark|(?:save|keep)\b.{0,70}\bfor later|saved cards?)\b"
)
_POINTING = re.compile(
    r"\b(?:it|this|that|these|those|them|both|one|isko|ise|yeh|ye|usko|first|second|third)\b"
)
_SEVERAL = re.compile(r"\b(?:both|them|these|those|all)\b")
_OTHER_THINGS = re.compile(
    r"\b(?:account|chat|history|conversation|profile|app|limit|emi|transaction|fee|charge)\b"
)
_DETAIL_WORDS = re.compile(
    r"\b(?:due|statement|bill|billing|nickname|name|digits?|details?|day|date|anniversary)\b"
)
_YES = re.compile(
    r"^(?:yes|yeah|yep|yup|ya|ok|okay|sure|confirm(?:ed)?|do it|go ahead|haan?|han|ji|theek hai|thik hai"
    r"|kar do|kardo|correct|right|perfect|looks good|save|add|remove|delete)"
    r"(?: (?:please|pls|it|that|this|them|do it|confirm|save it|add it|remove it|delete it|go ahead|sure|ji|hai|haan"
    r"|kar do|kardo|correct|right|looks good|s|is))*$"
)
_NO = re.compile(
    r"^(?:no|nope|nah|cancel|stop|don t|do not|nahi|nahin|mat|leave it|never ?mind|not now|rehne do)\b"
)
_ORDINALS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2}

_LIST = re.compile(
    r"\b(?:what|which|show|list|see|view|display|tell|open|how many|kitne|kaun ?se|konse|dikhao|batao)\b.{0,30}"
    r"\b(?:my (?:credit )?cards?|my wallet|mere (?:credit )?cards?|cards?(?: do| did)? i (?:have|own|hold|added))\b"
    r"|\b(?:my|mere) (?:credit )?(?:cards?|wallet)\b.{0,15}\b(?:dikhao|batao|show|list)\b"
    r"|^(?:my cards?|my wallet|mere cards?|cards? i (?:have|own))$|\bwhat(?: is| s)? in my wallet\b"
)
_NEXT_DUE = re.compile(
    r"\b(?:when|next|upcoming|any|which|what|show|kab)\b.{0,40}\b(?:due|bills?|payments?)\b|\bdue dates\b"
)
_MINE = re.compile(r"\b(?:my|me|mera|meri|mere|i|next|upcoming|due dates)\b")


@dataclass(slots=True)
class WalletCard:
    user_card_id: int
    facts: CardFacts
    nickname: Optional[str]
    last4: Optional[str]
    statement_day: Optional[int]
    due_day: Optional[int]
    anniversary_month: Optional[int]

    def fields(self) -> WalletFields:
        return WalletFields(
            nickname=self.nickname[:40] if self.nickname else None,
            last_4_digits=self.last4 if self.last4 and self.last4.isdigit() else None,
            statement_day=self.statement_day,
            due_day=self.due_day,
            anniversary_month=self.anniversary_month,
        )

    @property
    def label(self) -> str:
        return self.nickname or self.facts.name


@dataclass(slots=True)
class Outcome:
    """What to say, and what to show, for a request that needs no language model."""

    text: str
    action: Optional[ChatAction] = None
    wallet: list[WalletCardView] = field(default_factory=list)
    cards: list[CardFacts] = field(default_factory=list)  # for follow-ups such as "its fee?"
    confirm: bool = False  # the person said yes to the waiting action
    earlier: Optional[ActionStatus] = None  # new status of the waiting action


async def load_wallet(
    db: AsyncSession, user_id: int, snapshot: CatalogSnapshot
) -> list[WalletCard]:
    rows = await db.scalars(
        select(UserCard)
        .where(UserCard.user_id == user_id, UserCard.is_active.is_(True))
        .order_by(UserCard.sort_order, UserCard.id)
    )
    return [
        WalletCard(
            r.id,
            snapshot.by_id[r.card_id],
            r.nickname,
            r.last_4_digits,
            r.statement_day or r.billing_cycle_day,
            r.due_day,
            r.anniversary_month,
        )
        for r in rows
        if r.card_id in snapshot.by_id
    ]


def read_fields(text: str) -> tuple[WalletFields, str, list[str]]:
    """The details in a message, the rest of the message, and what was wrong with them."""
    rest, problems = text, []

    def take(*patterns: re.Pattern[str]) -> Optional[str]:
        nonlocal rest
        for pattern in patterns:
            if match := pattern.search(rest):
                rest = f"{rest[: match.start()]} , {rest[match.end() :]}"
                return match[1].strip()
        return None

    def day(name: str, raw: Optional[str]) -> Optional[int]:
        if raw is None:
            return None
        if 1 <= int(raw) <= 31:
            return int(raw)
        problems.append(f"The {name} day must be from 1 to 31, so I left out {raw}.")
        return None

    last4 = take(_LAST4)
    nickname = take(_NICKNAME)
    due = day("due", take(_DUE, _DUE_AFTER))
    statement = day("statement", take(_STATEMENT))
    month = take(_ANNIVERSARY)
    fields = WalletFields(
        nickname=nickname,
        last_4_digits=last4,
        due_day=due,
        statement_day=statement,
        anniversary_month=_MONTH_NAMES.index(month.lower()[:3]) + 1 if month else None,
    )
    return fields, rest, problems


def _card(facts: CardFacts, row: Optional[WalletCard] = None) -> ActionCard:
    return ActionCard(
        id=facts.id,
        slug=facts.slug,
        name=facts.name,
        bank=facts.bank,
        image_url=facts.image,
        network=facts.network,
        user_card_id=row.user_card_id if row else None,
        nickname=row.nickname if row else None,
        last_4_digits=row.last4 if row else None,
    )


def _nth(day: int) -> str:
    suffix = "th" if 10 <= day % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def describe(card: Optional[ActionCard], f: WalletFields, place: str = "") -> str:
    """'**HDFC Millennia** ending 1234 to your wallet, due on the 5th'"""
    parts = [f"**{card.name if card else 'your card'}**"]
    if f.last_4_digits:
        parts[0] += f" ending {f.last_4_digits}"
    parts[0] += place
    if f.nickname and card and f.nickname.lower() != card.name.lower():
        parts.append(f"called “{f.nickname}”")
    if f.statement_day:
        parts.append(f"statement on the {_nth(f.statement_day)}")
    if f.due_day:
        parts.append(f"due on the {_nth(f.due_day)}")
    if f.anniversary_month:
        parts.append(f"renewing in {_MONTH_NAMES[f.anniversary_month - 1].title()}")
    return ", ".join(parts)


class CommandReader:
    """Reads one message. Everything it needs is passed in, so it is easy to test."""

    def __init__(
        self,
        question: str,
        *,
        snapshot: CatalogSnapshot,
        wallet: Optional[list[WalletCard]],  # None for a guest
        pending: Optional[ChatAction] = None,
        earlier: Optional[list[int]] = None,  # card ids from the last answer
        focus: Optional[CardFacts] = None,
        card_number_last4: Optional[str] = None,
    ):
        self.snapshot = snapshot
        self.wallet = wallet
        self.pending = pending
        self.fields, rest, self.problems = read_fields(question)
        if card_number_last4 and not self.fields.last_4_digits:
            self.fields.last_4_digits = card_number_last4
        self.raw = question
        self.text = _ADD_ON.sub("", normalize(question).replace("'", " ").replace("’", " "))
        self.rest = re.sub(r"\[\w+ removed\]", " ", rest)
        self.words = set(self.text.split())
        # "Remind me to pay my Millennia on the 18th" has the name inside the due date phrase.
        self.named = snapshot.find_cards(self.rest, limit=_MAX_ITEMS) or snapshot.find_cards(
            question, limit=_MAX_ITEMS
        )
        self.earlier = [snapshot.by_id[i] for i in earlier or [] if i in snapshot.by_id]
        if focus:
            self.earlier = [focus]
        self.given = self.fields.given()
        asks = "?" in question or bool(_ASKS.search(self.text))
        self.asks = asks and not _POLITE.search(self.text)

    def read(self) -> Optional[Outcome]:
        if self.pending and (outcome := self._continue(self.pending)):
            return outcome
        if outcome := self._look_up():
            return outcome
        if kind := self._kind():
            return self._propose(kind)
        return None

    # --- Reading ---------------------------------------------------------------

    def _kind(self) -> Optional[str]:
        t = self.text
        if self.asks:
            return None
        pointing = bool(self.earlier and _POINTING.search(t))
        wallet_word = bool(_WALLET_WORD.search(t))
        has_card = bool(self.named or pointing)
        says_card = has_card or wallet_word or "card" in self.words
        if _REMOVE.search(t):
            if _OTHER_THINGS.search(t) and not has_card:
                return None
            if _SHORTLIST.search(t):
                return "shortlist_remove"
            return "wallet_remove" if says_card or self.fields.last_4_digits else None
        if _SHORTLIST.search(t):
            return "shortlist_add" if has_card else None
        if _ADD.search(t):
            return "wallet_add" if says_card or self._unknown_name() else None
        if _SAVE.search(t) and has_card:
            return "wallet_add" if wallet_word or self.given else "shortlist_add"
        if _UPDATE.search(t) and (
            self.given or (says_card and (_DETAIL_WORDS.search(t) or len(self.words) <= 5))
        ):
            return "wallet_update"
        if self.given and (self.named or pointing or re.search(r"\b(?:my|mera|meri)\b", t)):
            # "My Axis Ace is due on the 5th" updates a card, or adds it if it is new.
            return "wallet_update" if self.wallet and self._rows() else "wallet_add"
        if _OWN.search(t) and self.named and not _NOT_OWN.search(t):
            return "wallet_add"
        return None

    def _unknown_name(self) -> str:
        """What is left of an "add ..." request once the words we understand are gone."""
        skip = STOPWORDS | self.snapshot.common | {"wallet", "list", "add", "new", "want", "need"}
        return " ".join(
            t
            for t in tokens(self.rest)
            if t not in skip and not t.isdigit() and not _ADD.search(t) and not _SAVE.search(t)
        )

    def _rows(self) -> list[WalletCard]:
        """The wallet cards a message is about."""
        wallet = self.wallet or []
        if last4 := self.fields.last_4_digits:
            if rows := [w for w in wallet if w.last4 == last4]:
                return rows
        spoken = f" {' '.join(tokens(self.rest))} "
        by_nickname = [
            w
            for w in wallet
            if w.nickname
            and len(w.nickname) > 2
            and w.nickname.lower() != w.facts.name.lower()
            and f" {' '.join(tokens(w.nickname))} " in spoken
        ]
        if by_nickname:
            return by_nickname
        if self.named:
            families = {c.family for c in self.named}
            return [w for w in wallet if w.facts.family in families]
        if self.earlier and _POINTING.search(self.text):
            ids = {c.id for c in self._pointed_at()}
            if rows := [w for w in wallet if w.facts.id in ids]:
                return rows
        banks = set(self.snapshot.find_banks(self.rest))
        if banks and (rows := [w for w in wallet if w.facts.bank_slug in banks]):
            return rows
        return wallet

    def _pointed_at(self) -> list[CardFacts]:
        chosen = [
            self.earlier[i]
            for w, i in _ORDINALS.items()
            if w in self.words and i < len(self.earlier)
        ]
        return chosen or self.earlier

    def _versions(self, facts: CardFacts) -> list[ActionCard]:
        """Network versions of one card, so the person can correct Visa to RuPay."""
        same = [c for c in self.snapshot.cards if c.family == facts.family and c.name != facts.name]
        same.sort(key=lambda c: not c.issuing)
        unique = {c.name: c for c in reversed(same)}
        versions = [facts, *reversed(unique.values())]
        return [_card(c) for c in versions[:_MAX_OPTIONS]] if len(versions) > 1 else []

    # --- Proposing -------------------------------------------------------------

    def _propose(self, kind: str) -> Outcome:
        if kind == "wallet_add":
            items, text = self._add_items()
        elif kind in ("wallet_update", "wallet_remove"):
            if self.wallet is not None and not self.wallet:
                return Outcome(
                    "Your wallet is empty, so there is nothing to change. "
                    "To add a card, say “Add HDFC Millennia ending 1234”."
                )
            items, text = self._wallet_items(kind)
        else:
            cards = self.named or self._pointed_at()
            items = [ActionItem(card=_card(c)) for c in cards[:_MAX_ITEMS]]
            if len(cards) > 1 and not self.named and not _SEVERAL.search(self.text):
                items = [ActionItem(options=[_card(c) for c in cards])]
            names = ", ".join(f"**{c.name}**" for c in cards[:_MAX_ITEMS])
            verb = "Save" if kind == "shortlist_add" else "Remove"
            place = "to" if kind == "shortlist_add" else "from"
            text = f"{verb} {names} {place} your shortlist?"
            if not items or items[0].card is None:
                text = "Which card do you mean?"

        status: ActionStatus = "proposed"
        if not items or any(i.card is None for i in items):
            status = "needs_card"
        elif self.wallet is None:
            status = "needs_sign_in"
            text = "Sign in to do this. I will keep the details you typed."
        if self.problems:
            text += "\n\n" + " ".join(self.problems)
        return Outcome(
            text,
            ChatAction(type=kind, status=status, items=items),
            cards=[self.snapshot.by_id[i.card.id] for i in items if i.card],
        )

    def _add_items(self) -> tuple[list[ActionItem], str]:
        groups = self._cards_with_fields()
        if (
            not groups
            and self.earlier
            and (_POINTING.search(self.text) or not self._unknown_name())
        ):
            pointed = self._pointed_at()
            groups = [([c], self.fields) for c in pointed]
            if len(pointed) > 1 and not _SEVERAL.search(self.text):
                groups = [(pointed, self.fields)]  # Unclear which one, so ask.
        if not groups:
            unknown = self._unknown_name()
            text = (
                f"I could not find “{unknown}” in our card list. Check the spelling, or type the bank "
                "and card name, such as HDFC Millennia."
                if unknown
                else "Which card do you want to add? Type its name, such as HDFC Millennia."
            )
            # Keep the details, so the next message only has to name the card.
            return ([ActionItem(fields=self.fields)] if self.given else []), text

        items = []
        for options, fields in groups[:_MAX_ITEMS]:
            if len(options) > 1:
                items.append(ActionItem(options=[_card(c) for c in options], fields=fields))
                continue
            items.append(self._add_item(options[0], fields))
        if any(i.card is None for i in items):
            return items, "I found more than one match. Which one do you have?"
        if len(items) == 1:
            return items, f"Add {describe(items[0].card, items[0].fields, ' to your wallet')}?"
        names = _join([f"**{i.card.name}**" for i in items if i.card])
        return items, f"Add {names} to your wallet?"

    def _add_item(self, facts: CardFacts, fields: WalletFields) -> ActionItem:
        held = [w for w in self.wallet or [] if w.facts.family == facts.family]
        note = None
        if held:
            digits = f" ending {held[0].last4}" if held[0].last4 else ""
            note = (
                f"You already have this card{digits}. Add it again only if you hold a second one."
            )
            if not fields.nickname:
                fields = fields.model_copy(
                    update={"nickname": f"{facts.name[:36]} {len(held) + 1}"}
                )
        return ActionItem(
            card=_card(facts), options=self._versions(facts), fields=fields, note=note
        )

    def _cards_with_fields(self) -> list[tuple[list[CardFacts], WalletFields]]:
        """Splits "Millennia ending 1234 and Axis Ace ending 5678" into two cards."""
        if len(self.named) == 1:
            return [(self.named, self.fields)]
        if not self.named:
            return []
        groups: list[tuple[list[CardFacts], WalletFields]] = []
        for part in re.split(r"[,;&+\n]|\b(?:and|aur)\b", self.raw, flags=re.IGNORECASE):
            fields, rest, _ = read_fields(part)
            cards = self.snapshot.find_cards(rest)
            if cards:
                groups.append((cards, fields))
            elif groups and fields.given():
                groups[-1] = (groups[-1][0], groups[-1][1].model_copy(update=fields.given()))
        seen = {c.family for cards, _ in groups for c in cards}
        # "Miles & More" is one name that the split broke apart.
        groups += [([c], WalletFields()) for c in self.named if c.family not in seen and not groups]
        return groups

    def _wallet_items(self, kind: str) -> tuple[list[ActionItem], str]:
        if self.wallet is None:
            return [ActionItem(card=_card(c), fields=self.fields) for c in self.named[:1]] or [
                ActionItem(fields=self.fields, card=None)
            ], "Sign in to change your wallet."
        rows = self._rows()
        verb = "change" if kind == "wallet_update" else "remove"
        fields = self.fields
        if any(w.last4 == fields.last_4_digits for w in rows if fields.last_4_digits):
            # "The card ending 1234" picks the card. It is not a new value.
            fields = fields.model_copy(update={"last_4_digits": None})
        if not rows:
            names = ", ".join(c.name for c in self.named) or "that card"
            return [
                ActionItem(options=[_card(w.facts, w) for w in self.wallet], fields=fields)
            ], f"{names} is not in your wallet. Which card do you want to {verb}?"
        if len(rows) > 1:
            return [
                ActionItem(options=[_card(w.facts, w) for w in rows], fields=fields)
            ], f"Which card do you want to {verb}?"
        return self._wallet_item(kind, rows[0], fields)

    @staticmethod
    def _wallet_item(
        kind: str, row: WalletCard, fields: WalletFields
    ) -> tuple[list[ActionItem], str]:
        item = ActionItem(card=_card(row.facts, row), fields=fields, current=row.fields())
        digits = f" ending {row.last4}" if row.last4 else ""
        if kind == "wallet_remove":
            return [item], f"Remove **{row.label}**{digits} from your wallet?"
        if not fields.given():
            return [item], f"What should change for **{row.label}**? Edit it below, or tell me."
        changed = describe(_card(row.facts, row), fields).partition(", ")[2]
        if fields.last_4_digits:
            changed = ", ".join(filter(None, [f"ending {fields.last_4_digits}", changed]))
        return [item], f"Update **{row.label}**{digits}: {changed}?"

    # --- Continuing ------------------------------------------------------------

    def _continue(self, action: ChatAction) -> Optional[Outcome]:
        if action.status not in ("proposed", "needs_card", "needs_sign_in"):
            return None
        if _NO.search(self.text) and len(self.words) <= 5:
            return Outcome("Okay, I have not changed anything.", earlier="cancelled")
        if action.status == "proposed" and _YES.match(self.text):
            cards = [self.snapshot.by_id[i.card.id] for i in action.items if i.card]
            return Outcome("", confirm=True, cards=[c for c in cards if c])
        if self.asks or _ADD.search(self.text) or _REMOVE.search(self.text):
            return None
        if action.status == "needs_card":
            return self._pick_card(action)
        if action.status == "proposed" and len(action.items) == 1:
            return self._refine(action)
        return None

    def _refine(self, action: ChatAction) -> Optional[Outcome]:
        """ "Due on the 5th" or "the RuPay one", said while a form is open."""
        item = action.items[0]
        assert item.card is not None
        facts = self.snapshot.by_id.get(item.card.id)
        if facts is None or any(c.family != facts.family for c in self.named):
            return None
        network = next((v for k, v in NETWORK_WORDS.items() if k in self.words), None)
        version = next((o for o in item.options if network and o.network == network), None)
        if re.fullmatch(r"\d{4}", self.text):
            self.given = {"last_4_digits": self.text}
        if not self.given and not version:
            return None
        fields = item.fields.model_copy(update=self.given)
        updated = item.model_copy(update={"fields": fields, "card": version or item.card})
        if action.type == "wallet_add":
            text = f"Add {describe(updated.card, fields, ' to your wallet')}?"
        else:
            row = next(
                (w for w in self.wallet or [] if w.user_card_id == item.card.user_card_id), None
            )
            if row is None:
                return None
            _, text = self._wallet_item(action.type, row, fields)
        return Outcome(
            text,
            action.model_copy(update={"items": [updated]}),
            cards=[facts],
            earlier="replaced",
        )

    def _pick_card(self, action: ChatAction) -> Optional[Outcome]:
        waiting = next((i for i in action.items if i.card is None), None)
        options = waiting.options if waiting else []
        kept = waiting.fields if waiting else WalletFields()
        self.fields = kept.model_copy(update=self.given)
        self.given = self.fields.given()

        chosen = [options[i] for w, i in _ORDINALS.items() if w in self.words and i < len(options)]
        if options and not chosen:
            banks = set(self.snapshot.find_banks(self.rest))
            families = {c.family for c in self.named}
            digits = re.findall(r"\b\d{4}\b", self.raw)
            chosen = [
                o
                for o in options
                if (facts := self.snapshot.by_id.get(o.id))
                and (
                    (families and facts.family in families)
                    or (not families and facts.bank_slug in banks)
                    or (o.last_4_digits and o.last_4_digits in digits)
                    or (o.nickname and o.nickname.lower() in self.text)
                )
            ]
        if len(chosen) == 1 and (facts := self.snapshot.by_id.get(chosen[0].id)):
            if action.type in ("wallet_update", "wallet_remove"):
                row = next(
                    (w for w in self.wallet or [] if w.user_card_id == chosen[0].user_card_id), None
                )
                if row is None:
                    return None
                items, text = self._wallet_item(action.type, row, kept)
                proposal = ChatAction(type=action.type, status="proposed", items=items)
                return Outcome(text, proposal, cards=[facts], earlier="replaced")
            self.named = [facts]
        if not self.named:
            # A short reply was probably a card name. Anything longer is a new topic.
            if len(self.words) > 5 or action.type != "wallet_add":
                return None
        outcome = self._propose(action.type)
        outcome.earlier = "replaced"
        return outcome

    # --- Looking up ------------------------------------------------------------

    def _look_up(self) -> Optional[Outcome]:
        """ "What cards do I have?" and "When is my next payment due?" """
        t = self.text
        wants_due = _NEXT_DUE.search(t) and _MINE.search(t) and not _UPDATE.search(t)
        if wants_due and re.search(r"\b(?:minimum|miss|late|only|happens|if|calculate)\b", t):
            return None  # A question about how due dates work.
        wants_list = bool(_LIST.search(t)) and not re.search(
            r"\b(?:should|best|better|for|use|good|lounges?|forex|rewards?)\b", t
        )
        if not wants_due and not wants_list:
            return None
        if self.wallet is None:
            what = "payment dates" if wants_due else "cards"
            return Outcome(f"Sign in to see your {what}. Your wallet is private to your account.")
        if not self.wallet:
            return Outcome(
                "Your wallet is empty. To add a card, say “Add HDFC Millennia ending 1234, due on the 5th”."
            )
        rows = self._rows() if (self.named or self.fields.last_4_digits) else self.wallet
        views = [view(w) for w in rows or self.wallet]
        if wants_due:
            return Outcome(self._due_text(views, rows), wallet=views, cards=[w.facts for w in rows])
        return Outcome(self._list_text(views), wallet=views, cards=[w.facts for w in self.wallet])

    @staticmethod
    def _due_text(views: list[WalletCardView], rows: list[WalletCard]) -> str:
        if not rows:
            return "That card is not in your wallet. Here are the cards you have."
        views.sort(key=lambda v: 99 if v.days_until_due is None else v.days_until_due)
        missing = [v for v in views if v.due_day is None]
        dated = [v for v in views if v.due_day is not None]
        parts = []
        if dated:
            first = dated[0]
            when = {0: "today", 1: "tomorrow"}.get(
                first.days_until_due or 0, f"in {first.days_until_due} days"
            )
            name = first.card.nickname or first.card.name
            parts.append(f"**{name}** is due {when}, on the {_nth(first.due_day or 1)}.")
        if missing:
            name = missing[0].card.nickname or missing[0].card.name
            count = "One card has" if len(missing) == 1 else f"{len(missing)} cards have"
            parts.append(
                f"{count} no due day yet. Tell me, for example: “{name} is due on the 5th”."
            )
        return " ".join(parts)

    @staticmethod
    def _list_text(views: list[WalletCardView]) -> str:
        count = "1 card" if len(views) == 1 else f"{len(views)} cards"
        fees = [v.renewal_fee for v in views if v.renewal_fee is not None]
        text = f"You have {count} in your wallet."
        if fees and sum(fees):
            known = "" if len(fees) == len(views) else f" for the {len(fees)} with a listed fee"
            text += (
                f" Yearly fees{known} add up to {inr(sum(fees) * GST)} with GST, before any waiver."
            )
        elif len(fees) == len(views):
            text += " None of them has a yearly fee."
        return text


def view(w: WalletCard) -> WalletCardView:
    return WalletCardView(
        user_card_id=w.user_card_id,
        card=_card(w.facts, w),
        statement_day=w.statement_day,
        due_day=w.due_day,
        days_until_due=days_until_day_of_month(w.due_day) if w.due_day else None,
        renewal_fee=w.facts.renewal_fee,
    )


# --- Doing -----------------------------------------------------------------------


async def apply(
    db: AsyncSession, message_id: int, user_id: int, choices: Optional[list[ActionChoice]] = None
) -> ChatAction:
    """Carries out a confirmed action once, however many times it is confirmed."""
    message = await db.scalar(select(AiMessage).where(AiMessage.id == message_id).with_for_update())
    stored = (message.payload or {}).get("action") if message else None
    if not message or not stored:
        raise NotFoundError("There is nothing to confirm here.")
    action = ChatAction.model_validate(stored)
    if action.status == "done":
        return action
    if action.status not in ("proposed", "needs_card"):
        raise ConflictError("This request is no longer open. Please ask again.")

    items = _final_items(action, choices)
    done = action.model_copy(update={"status": "done", "items": items})
    # Set before the change, so both are committed together.
    message.payload = {**message.payload, "action": done.model_dump()}
    try:
        failed = 0
        for item in items:
            try:
                await _apply_one(db, action.type, user_id, item)
            except AppException as exc:
                if len(items) == 1:
                    raise
                failed += 1
                item.note = exc.message
        if failed == len(items):
            raise ConflictError(items[0].note or "Could not save these cards.")
        message.payload = {**message.payload, "action": done.model_dump()}
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("You already have this card with the same nickname.") from exc
    return done


def _final_items(action: ChatAction, choices: Optional[list[ActionChoice]]) -> list[ActionItem]:
    """The proposal with the person's edits. Only cards that were offered are accepted."""
    if not choices:
        if any(i.card is None for i in action.items) or not action.items:
            raise ValidationError("Choose a card first.")
        return [i.model_copy() for i in action.items]
    if len(choices) != len(action.items):
        raise ValidationError("The confirmed cards do not match the request.")
    items = []
    for item, choice in zip(action.items, choices):
        offered = [*item.options, *([item.card] if item.card else [])]
        card = next(
            (
                o
                for o in offered
                if o.id == choice.card_id and o.user_card_id == choice.user_card_id
            ),
            None,
        )
        if card is None:
            raise ValidationError("That card was not one of the choices.")
        items.append(item.model_copy(update={"card": card, "fields": choice.fields}))
    return items


async def _apply_one(db: AsyncSession, kind: str, user_id: int, item: ActionItem) -> None:
    from app.services.discovery_service import discovery_service
    from app.services.user_card_service import user_card_service

    card = item.card
    assert card is not None
    if kind == "wallet_add":
        # The catalog's short name drops the bank, which leaves names like "Ace" and "Cashback".
        details = {"nickname": card.name[:40], **item.fields.given()}
        added = await user_card_service.add_card(
            db, user_id, AddUserCardRequest(card_id=card.id, **details)
        )
        card.user_card_id = added.id
        card.nickname, card.last_4_digits = added.nickname, added.last_4_digits
    elif kind == "wallet_update":
        if not item.fields.given():
            raise ValidationError("Nothing to change yet. Fill in at least one detail.")
        changed = await user_card_service.update_card(
            db, user_id, card.user_card_id or 0, UpdateUserCardRequest(**item.fields.given())
        )
        card.nickname, card.last_4_digits = changed.nickname, changed.last_4_digits
    elif kind == "wallet_remove":
        await user_card_service.remove_card(db, user_id, card.user_card_id or 0)
    elif kind == "shortlist_add":
        await discovery_service.save_card(db, user_id, card.id)
    else:
        await discovery_service.remove_saved(db, user_id, card.id)


def _join(names: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""


def done_text(action: ChatAction) -> str:
    saved = [i for i in action.items if not (len(action.items) > 1 and i.note and not i.card)]
    names = _join([f"**{i.card.nickname or i.card.name}**" for i in saved if i.card])
    verb = "is" if len(saved) == 1 else "are"
    if action.type == "wallet_add":
        text = f"Done. {names} {verb} in your wallet."
        if any(i.fields.due_day for i in saved):
            return f"{text} I will count down to the due date for you."
        return f"{text} Tell me the due day to track its payments, such as “due on the 5th”."
    return {
        "wallet_update": f"Done. {names} {verb} updated.",
        "wallet_remove": f"Done. {names} {verb} no longer in your wallet.",
        "shortlist_add": f"Saved. {names} {verb} on your shortlist.",
        "shortlist_remove": f"Done. {names} {verb} off your shortlist.",
    }[action.type]
