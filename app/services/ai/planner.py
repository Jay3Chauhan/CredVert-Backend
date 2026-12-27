"""
Reads a question without a language model: which cards, which filters, how much money.

Doing this in code keeps answers repeatable and saves the free model quota for writing.
"""

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from app.services.ai.catalog import (
    CATEGORIES,
    NETWORK_WORDS,
    PERKS,
    CardFacts,
    CatalogSnapshot,
    Filters,
)
from app.services.ai.text import keywords, normalize, tokens

_AMOUNT = re.compile(
    r"(?P<cur>₹|\brs\.?|\binr\b)?\s*(?<![\w.])(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<unit>k|l|lac|lacs|lakh|lakhs|lpa|cr|crore|crores|thousand|hazar|hazaar)?\b(?!\s*%)",
    re.IGNORECASE,
)
_UNITS = {"k": 1e3, "t": 1e3, "h": 1e3, "l": 1e5, "c": 1e7}
_FREE = re.compile(
    r"\b(lifetime free|life time free|ltf|free (?:credit )?cards?"
    r"|(?:no|zero|without|bina|0) (?:any )?(?:annual |yearly |joining |renewal )?(?:fees?|charges?))\b"
)
_LIMIT = re.compile(
    r"\b(under|below|less than|upto|up to|within|max|maximum|se kam|not more than)\b"
)
_FEE = re.compile(r"\b(fees?|charges?)\b")
_INCOME = re.compile(r"\b(salary|income|earn|earning|salaried|lpa|ctc|kamata|kamai)\b")
_YEARLY = re.compile(r"\b(lpa|per annum|annual(?:ly)?|yearly|per year|a year|ctc)\b")
_MONTHLY = re.compile(r"\b(monthly|per month|a month|every month|mahina|mahine)\b")
_BEST = re.compile(
    r"\b(best|top|suggest|recommend|recommendation|which (?:[\w-]+ ){0,4}cards?|cards? (?:for|with|under"
    r"|below|without)|list|options|konsa|kaunsa|kaun sa|konsi|kaunsi|good cards?|accha|show me|need a"
    r"|want a|looking for)\b"
)
_EXPLAIN = re.compile(
    r"^(?:what (?:is|are|does|happens)|how (?:do|does|can|to|much is|is)|why|explain|meaning|define"
    r"|should i|can i|is it|kya hota)\b"
)
_FOLLOW_UP = re.compile(
    r"\b(it|its|this|that|them|they|these|those|both|one|ones|uska|uski|iska|iski|isme|usme|inme"
    r"|dono|first|second|third|former|latter|same|other|only|instead|cheaper)\b"
    r"|^which (?:has|have|is|gives|earns)\b|^(?:and|aur|what about|how about|or|but|then)\b"
)
_ITS = re.compile(r"\b(it|its|iska|iski|isme)\b")
_WALLET = re.compile(
    r"\b(my (?:own |existing |current )?(?:credit )?cards|(?:mere|meri|my) (?:paas|pass)|my wallet|cards i (?:have|own|hold)|mere cards?"
    r"|which of my)\b"
)
_GREETING = re.compile(
    r"^(?:hi+|hey+|hello+|namaste|namaskar|good (?:morning|afternoon|evening)|yo|hola)"
    r"(?: there| bot| credvert)?$"
)
_THANKS = re.compile(
    r"^(?:ok(?:ay)? )?(?:thanks?|thank you|thx|shukriya|dhanyavaad|great|nice|cool|ok(?:ay)?)(?: .{0,20})?$"
)
# Words that ask for a list without saying what kind.
_LIST_WORDS = set(
    "top good suggest recommend recommendation list options need looking accha nice".split()
)
# Groups of people the filters do not cover. Text search finds their cards.
_AUDIENCES = set(
    "student students women woman senior nri doctor doctors farmer medical defence army".split()
)
_ORDINALS = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2}


@dataclass(slots=True)
class Plan:
    intent: str = "general"  # greeting, thanks, card, list, general
    cards: list[CardFacts] = field(default_factory=list)
    filters: Filters = field(default_factory=Filters)
    amount: Optional[float] = None
    monthly: bool = False
    wants_wallet: bool = False
    wants_list: bool = False
    words: frozenset[str] = frozenset()
    explain: bool = False

    def to_state(self, shown: list[int]) -> dict[str, Any]:
        """What the next turn needs in order to understand "and its fee?"."""
        return {
            "intent": self.intent,
            "cards": [c.id for c in self.cards] or shown,
            "filters": asdict(self.filters),
            "amount": self.amount,
            "monthly": self.monthly,
        }


def _amounts(text: str) -> list[float]:
    found = []
    for m in _AMOUNT.finditer(text):
        unit = (m["unit"] or "").lower()
        value = float(m["num"].replace(",", "")) * _UNITS.get(unit[:1], 1)
        # A bare small number is a count ("2 cards"), a due day, or a score digit.
        if m["cur"] or unit or value >= 100:
            found.append(value)
    return found


def _category(words: set[str]) -> Optional[str]:
    scores = {name: len(ask & words) for name, (ask, _) in CATEGORIES.items()}
    best = max(scores, key=lambda n: scores[n])
    return best if scores[best] else None


def _filters(raw: str, text: str, snapshot: CatalogSnapshot) -> tuple[Filters, Optional[float]]:
    words = set(tokens(text))
    f = Filters(category=_category(words), bank_slugs=snapshot.find_banks(text))
    # "gold" and "premium" describe a card far more often than jewellery or insurance.
    if f.category == "Jewellery" and not words & {"jewellery", "jewelry", "buy", "buying"}:
        f.category = None
    if f.category == "Insurance" and "insurance" not in words:
        f.category = None
    f.network = next((v for k, v in NETWORK_WORDS.items() if k in words), None)
    if f.category == "UPI":
        f.network = f.network or "RUPAY"  # Only RuPay credit cards work on UPI.
    f.lifetime_free = bool(_FREE.search(text))
    if "lounge" in words or "lounges" in words:
        f.lounge = (
            "RAILWAY"
            if words & {"railway", "train", "station"}
            else "INTERNATIONAL"
            if "international" in words
            else "any"
        )
        if f.category in ("Travel", "International"):
            f.category = None
    if words & {"forex", "markup"} and words & {
        "zero",
        "low",
        "lowest",
        "no",
        "best",
        "0",
        "without",
    }:
        f.low_forex = True
        f.category = None
    f.fd = bool(words & {"fd", "secured"}) or "fixed deposit" in text
    f.business = "business" in words
    f.perk = next((v for k, v in PERKS.items() if k in words), None)
    if f.perk == "MOVIES_AND_EVENTS":
        f.category = None

    amount: Optional[float] = None
    if not words & {"cibil", "score"} and (values := _amounts(raw)):
        if _INCOME.search(text) and not _FEE.search(text):
            income = values[0]
            yearly = _YEARLY.search(text) or income >= 300_000
            f.income = income if yearly else income * 12
            values = values[1:]
        elif _LIMIT.search(text) and (_FEE.search(text) or not f.category):
            f.max_fee, values = values[0], values[1:]
        amount = values[0] if values else None
    return f, amount


def make_plan(
    question: str,
    snapshot: CatalogSnapshot,
    previous: Optional[dict[str, Any]] = None,
    focus: Optional[CardFacts] = None,
) -> Plan:
    """`focus` is the card on screen. It answers any question that names no other card."""
    text = normalize(question)
    if _GREETING.match(text):
        return Plan(intent="greeting")
    if len(text) < 40 and _THANKS.match(text):
        return Plan(intent="thanks")

    words = frozenset(tokens(text))
    filters, amount = _filters(question, text, snapshot)
    plan = Plan(
        cards=snapshot.find_cards(question),
        filters=filters,
        amount=amount,
        monthly=bool(_MONTHLY.search(text)),
        wants_wallet=bool(_WALLET.search(text)),
        words=words,
        explain=bool(_EXPLAIN.match(text)) and not re.search(r"\b(best|which)\b", text),
    )
    wants_list = plan.wants_list = bool(_BEST.search(text))
    if plan.cards:
        # In "best card for swiggy orders" the shop name is the spend, not the card.
        shops = {w for ask, _ in CATEGORIES.values() for w in ask}
        only_shops = all(c.name_tokens & words <= shops for c in plan.cards)
        plan.intent = "list" if wants_list and only_shops else "card"
        if plan.intent == "list":
            plan.cards = []
        else:
            # "Amazon" in "Amazon Pay ICICI" is the card's name, not the spend.
            named = set().union(*(c.name_tokens for c in plan.cards))
            plan.filters = Filters(category=_category(set(words) - named))
    elif plan.wants_wallet:
        pass  # Their own cards, not a search of the catalog.
    elif not filters.is_empty() and not plan.explain and (wants_list or len(words) <= 6):
        plan.intent = "list"
    elif wants_list and "card" in text and not plan.explain:
        asked = set(keywords(text))
        specific = (asked - snapshot.common - _LIST_WORDS) | (asked & _AUDIENCES)
        plan.intent = "general" if specific else "list"

    if focus and not plan.cards and not plan.wants_wallet:
        # "Best card for fuel" still means a search. "Show me its benefits" does not.
        if not wants_list or _ITS.search(text):
            plan.cards, plan.intent = [focus], "card"
            plan.filters = Filters(category=filters.category)
            return plan

    if previous and not plan.wants_wallet:
        _carry_over(plan, previous, snapshot, text)
    return plan


def _carry_over(plan: Plan, previous: dict[str, Any], snapshot: CatalogSnapshot, text: str) -> None:
    """Fills the gaps in a follow-up question from the last turn."""
    if plan.cards or not (_FOLLOW_UP.search(text) and len(plan.words) <= 14):
        return
    earlier = [snapshot.by_id[i] for i in previous.get("cards") or [] if i in snapshot.by_id]
    if ordinals := [i for w, i in _ORDINALS.items() if w in plan.words]:
        plan.cards = [earlier[i] for i in ordinals if i < len(earlier)]
        if plan.cards:
            plan.intent, plan.filters = "card", Filters(category=plan.filters.category)
            return
    old = Filters(**(previous.get("filters") or {}))
    narrows = plan.filters != Filters(category=plan.filters.category)
    if previous.get("intent") == "list" and (narrows or plan.filters.category or "cheaper" in text):
        # "only lifetime free ones" narrows the earlier list.
        merged = asdict(old) | {k: v for k, v in asdict(plan.filters).items() if v}
        plan.filters, plan.intent = Filters(**merged), "list"
        if "cheaper" in text and earlier:
            fees = [c.renewal_fee for c in earlier if c.renewal_fee is not None]
            plan.filters.max_fee = max(0.0, min(fees) - 1) if fees else plan.filters.max_fee
    elif earlier:
        plan.cards, plan.intent = earlier[:4], "card"
        plan.filters = Filters(category=plan.filters.category or old.category)
    else:
        return
    if plan.amount is None and plan.filters.category == old.category:
        plan.amount, plan.monthly = previous.get("amount"), bool(previous.get("monthly"))
