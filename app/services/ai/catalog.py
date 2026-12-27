"""
In-memory catalog snapshot: card-name matching, structured search, and reward estimates.

The language model never does arithmetic or filtering. Everything numeric it can say comes
from here, so the rules about missing data live here too:

* A fee is None when the source does not say. The credit_cards table stores 0 in that case,
  which would wrongly read as free. One exception: the source leaves the joining fee blank
  on cards whose renewal fee is 0, and those really are free to join.
* The fee-waiver spend comes only from a published milestone, never from a guess.
* A reward cap is applied before cards are compared. 5% capped at ₹150 a month is not 5%.
* The source hides some earn rates. `earn_hidden` says how many, so answers can admit it.
"""

import asyncio
import difflib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.bank import Bank
from app.models.card import CreditCard
from app.models.card_tab import CardTab
from app.services.ai.text import STOPWORDS, tokens

SNAPSHOT_TTL_SECONDS = 6 * 3600

# category -> (words in a question, words in an earn row or exclusion)
CATEGORIES: dict[str, tuple[set[str], set[str]]] = {
    "Dining": (
        {"dining", "restaurant", "restaurants", "food", "swiggy", "zomato", "eating", "khana"},
        {"dining", "restaurant", "restaurants", "swiggy", "zomato", "order in"},
    ),
    "Grocery": (
        {"grocery", "groceries", "supermarket", "bigbasket", "blinkit", "zepto", "dmart", "kirana"},
        {"grocery", "departmental stores", "supermarket"},
    ),
    "Online Shopping": (
        {"online", "shopping", "amazon", "flipkart", "myntra", "ecommerce"},
        {"online", "e-commerce", "online shopping", "shopping"},
    ),
    "Travel": (
        {
            "travel",
            "flight",
            "flights",
            "hotel",
            "hotels",
            "airline",
            "airlines",
            "trip",
            "makemytrip",
        },
        {"travel", "flight", "flights", "hotel", "hotels", "airlines", "otas"},
    ),
    "Fuel": (
        {"fuel", "petrol", "diesel", "hpcl", "bpcl", "iocl"},
        {"fuel", "iocl", "bpcl", "hpcl"},
    ),
    "Utilities": (
        {"utility", "utilities", "electricity", "bill", "bills", "recharge", "broadband"},
        {"utilities", "utility"},
    ),
    "Rent": ({"rent"}, {"rent"}),
    "Insurance": ({"insurance", "premium"}, {"insurance"}),
    "Education": ({"education", "school", "college", "tuition"}, {"education"}),
    "UPI": ({"upi"}, {"upi"}),
    "Jewellery": ({"jewellery", "jewelry", "gold"}, {"jewellery"}),
    "Entertainment": (
        {"movie", "movies", "entertainment", "bookmyshow"},
        {"movies", "entertainment"},
    ),
    "International": (
        {"international", "abroad", "foreign", "overseas", "forex"},
        {"international"},
    ),
}

# The mobile app's category names. Anything else, and "International", gets the base rate.
APP_CATEGORIES = {name.lower(): name for name in CATEGORIES if name != "International"} | {
    "flights": "Travel",
    "hotels": "Travel",
    "groceries": "Grocery",
    "shopping": "Online Shopping",
    "utility": "Utilities",
    "movies": "Entertainment",
}

NETWORK_WORDS = {
    "visa": "VISA",
    "mastercard": "MASTERCARD",
    "rupay": "RUPAY",
    "amex": "AMEX",
    "diners": "DINERS_CLUB",
}
_NAME_NOISE = {"credit", "card", "cards", "bank", "the"}
# "Millennia (Diners Club)" names a network variant, not a different card.
_NETWORK_SUFFIX = re.compile(r"\((?:visa|mastercard|rupay|amex|diners club)\)", re.IGNORECASE)
# Words that are also ordinary English in a card question. Alone, they do not name a card.
_GENERIC = set(
    """cashback cash back gold platinum titanium silver classic select prime plus premium signature
    infinite world elite travel rewards reward rewardz business corporate metal fuel shopping
    lifestyle first smart easy money one my points purchase digital online shop freedom ultimate
    advantage edge pride black white blue red green reserve choice wealth privilege premier
    student fd secured women lounge dining food upi emi credit low free life lifetime new air
    miles airlines india indian national central union state select super royal global platina
    preferred general standard special basic savings salary number limit value welcome movie
    movies health medical farmer club visa mastercard rupay zero one
    charge charges international bonus virtual more earn account membership instant priority private
    max live power""".split()
)
# Banks often pay nothing on these, and the hidden rows may say so. A base rate is a guess.
UNCERTAIN_AT_BASE = {"Fuel", "Rent", "Utilities", "Insurance", "Education", "UPI"}
# Still marked open upstream, but the airline closed in November 2024.
_CLOSED_BRANDS = ("vistara",)
PERKS = {
    "golf": "GOLF",
    "concierge": "CONCIERGE",
    "movie": "MOVIES_AND_EVENTS",
    "movies": "MOVIES_AND_EVENTS",
    "bookmyshow": "MOVIES_AND_EVENTS",
}
GST = 1.18
# Used to rank cards when the question gives no amount.
TYPICAL_MONTHLY_SPEND = 20_000.0
_UNKNOWN_FEE = 1_000.0
# "A maximum of 1,500 cashback can be earned per statement cycle", but not "maximum spend of".
_CAP_LIMIT = re.compile(
    r"(?:max(?:imum)?\.?|capped at)\s+(?:of\s+|cashback\s+of\s+|accelerated\s+|only\s+)*(?:₹|rs\.?)?\s*"
    r"(\d[\d,]*(?:\.\d+)?)\s*(k\b)?",
    re.IGNORECASE,
)
_CAP_PERIOD = re.compile(
    r"\b(?:per|in a|a|each|every)\s+(?:billing\s+|calendar\s+|anniversary\s+|statement\s+(?=[mcqy]))?"
    r"(month|cycle|quarter|year|statement)\b",
    re.IGNORECASE,
)
# "10K Kiwis worth ₹2500" or "1 RP = ₹0.20": what the issuer itself says a point is worth.
_POINTS_WORTH = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(k)?\s*(?:bonus |edge |reward |additional )*"
    r"(?:points?|rps?|miles?|kiwis?|coins?|neucoins?|cashpoints?|edge rewards?)\b[^.₹]{0,30}?"
    r"(?:\b(?:worth|valued at|equivalent to|equal to)\b|=)\s*(?:of\s*)?(?:₹|rs\.?|inr)\s*"
    r"(\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
_MONTHS = {"month": 1, "cycle": 1, "statement": 1, "quarter": 3, "year": 12}
# Words in a card's name that people leave out.
_OPTIONAL = {"charge", "metal"}
_COMPARES = re.compile(r"\b(?:vs|versus|and|or|aur|ya)\b|[,&]", re.IGNORECASE)
_ALIASES = {
    "mmt": "makemytrip",
    "amazonpay": "amazon pay",
    "neu": "tata neu",
    "hdfcbank": "hdfc",
    "sc": "standard chartered",
    "scb": "standard chartered",
    "american express": "amex",
}


@dataclass(slots=True)
class CardFacts:
    id: int
    slug: str
    title: str
    name: str
    bank: str
    bank_slug: str
    joining_fee: Optional[float]
    renewal_fee: Optional[float]
    waiver_spend: Optional[float]
    forex: Optional[float]
    apr: Optional[float]
    return_min: float
    return_max: float
    network: Optional[str]
    lounges: list[str]
    is_fd: bool
    is_business: bool
    popular: bool
    issuing: bool
    best_suited: Optional[str]
    overview: Optional[str]
    salary_income: Optional[float]
    min_score: Optional[float]
    points_expiry: Optional[str]
    image: Optional[str]
    earn_rows: list[dict[str, Any]]
    earn_hidden: int
    exclusions: list[str]
    perks: dict[str, str] = field(default_factory=dict)  # benefit type -> first offer
    point_value: Optional[float] = None  # rupees, only when the issuer states it
    name_tokens: frozenset[str] = frozenset()
    family: str = ""

    @property
    def lifetime_free(self) -> bool:
        return self.joining_fee == 0 and self.renewal_fee == 0

    @property
    def base_row(self) -> Optional[dict[str, Any]]:
        return next((r for r in self.earn_rows if "base" in r["name"].lower()), None)


@dataclass(slots=True)
class Estimate:
    """What a card earns in one category. `rate` is None when the value is not published."""

    rate: Optional[float]
    basis: str  # excluded, category, merchant, base, unknown
    label: str
    cap: Optional[str] = None
    monthly_cap: Optional[float] = None  # rupees
    is_exact: bool = False  # cashback, or points with a stated value
    points_per_100: float = 0.0
    up_to: Optional[float] = None  # published maximum, when better rates exist but are hidden

    def reward_on(self, amount: Optional[float]) -> Optional[float]:
        """Rupees earned on one amount within one month, after the cap."""
        if not amount or not self.rate:
            return None
        reward = amount * self.rate / 100
        return min(reward, self.monthly_cap) if self.monthly_cap else reward


@dataclass(slots=True)
class Filters:
    category: Optional[str] = None
    bank_slugs: list[str] = field(default_factory=list)
    network: Optional[str] = None
    lifetime_free: bool = False
    max_fee: Optional[float] = None
    lounge: Optional[str] = None  # any, INTERNATIONAL, RAILWAY, DOMESTIC
    low_forex: bool = False
    fd: bool = False
    business: bool = False
    income: Optional[float] = None  # yearly
    perk: Optional[str] = None  # a PERKS value

    def is_empty(self) -> bool:
        return self == Filters()


def _float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def cap_per_month(text: Optional[str]) -> Optional[float]:
    """Points or rupees a cap allows in a month, or None when the wording is unclear."""
    if not text or not (limit := _CAP_LIMIT.search(text)):
        return None
    period = _CAP_PERIOD.search(text, limit.end())
    if not period:
        return None
    value = float(limit[1].replace(",", "")) * (1000 if limit[2] else 1)
    return value / _MONTHS[period[1].lower()]


def stated_point_value(text: str) -> Optional[float]:
    """Rupees per point, when every statement in the text agrees."""
    values = set()
    for count, thousand, rupees in _POINTS_WORTH.findall(text):
        points = float(count.replace(",", "")) * (1000 if thousand else 1)
        value = round(float(rupees.replace(",", "")) / points, 3) if points else 0
        if 0.05 <= value <= 2:
            values.add(value)
    return values.pop() if len(values) == 1 else None


def yearly_fee(card: "CardFacts", yearly_spend: float) -> Optional[float]:
    """Renewal fee with GST at this spend. Zero once the published waiver is reached."""
    if card.renewal_fee is None:
        return None
    if card.waiver_spend and yearly_spend >= card.waiver_spend:
        return 0.0
    return card.renewal_fee * GST


def _phrase_in(phrase: str, text: str) -> bool:
    return f" {phrase} " in f" {' '.join(tokens(text))} "


def _is_money(unit: str) -> bool:
    return "cashback" in unit.lower() or unit.strip().lower() in ("inr", "rs", "rs.", "₹")


def _share_earn_rows(cards: list[CardFacts]) -> None:
    """
    Some cards are in the source twice, and one entry can list a rate that the other hides.
    SBI Cashback's 5% on online shopping is one of those.
    """
    twins: dict[str, list[CardFacts]] = {}
    for card in cards:
        twins.setdefault(card.title.lower(), []).append(card)
    for group in twins.values():
        if len(group) < 2:
            continue
        rows = {(r["name"].lower(), r["points"], r["per"]): r for c in group for r in c.earn_rows}
        for card in group:
            known = {(r["name"].lower(), r["points"], r["per"]) for r in card.earn_rows}
            extra = [row for key, row in rows.items() if key not in known]
            card.earn_rows = [*card.earn_rows, *extra]
            card.earn_hidden = max(0, card.earn_hidden - len(extra))


class CatalogSnapshot:
    def __init__(self, cards: list[CardFacts]):
        _share_earn_rows(cards)
        self.cards = cards
        self.by_id = {c.id: c for c in cards}
        self.banks = {c.bank_slug: c.bank for c in cards}
        frequency = Counter(t for c in cards for t in c.name_tokens)
        self._weight = {t: 1.0 / n for t, n in frequency.items()}
        self._bank_tokens = {
            slug: frozenset(t for t in tokens(name) if t not in ("bank", "of", "first"))
            for slug, name in self.banks.items()
        }
        # "KVB Gold (SBI)" is not named by the word SBI alone.
        self._bank_words = frozenset().union(*self._bank_tokens.values()) - STOPWORDS
        self.common = _GENERIC.union(STOPWORDS, self._bank_words)
        self._vocabulary = [t for t in frequency if len(t) >= 5 and t not in _GENERIC]

    # --- Names ---------------------------------------------------------------

    def _expand(self, text: str) -> set[str]:
        lowered = " ".join(tokens(text))
        for alias, full in _ALIASES.items():
            if _phrase_in(alias, lowered):
                lowered += f" {full}"
        # Card fans write DCB for Diners Club Black. DCB is also a bank.
        if _phrase_in("dcb", lowered) and not _phrase_in("dcb bank", lowered):
            lowered = lowered.replace("dcb", "hdfc diners club black")
        words = set(lowered.split())
        known = set(self._weight) | _GENERIC | {w for q, _ in CATEGORIES.values() for w in q}
        for word in list(words):
            if len(word) >= 5 and word not in known:
                words.update(difflib.get_close_matches(word, self._vocabulary, n=1, cutoff=0.84))
        return words

    def find_banks(self, text: str) -> list[str]:
        words = self._expand(text)
        return [slug for slug, need in self._bank_tokens.items() if need and need <= words]

    def find_cards(self, text: str, limit: int = 4) -> list[CardFacts]:
        """Cards named in the text. Variants of one card count once."""
        found = self._find(text)
        # "Axis Magnus vs Burgundy Magnus": read whole, the longer name hides the shorter one.
        parts = _COMPARES.split(text)
        if found and len(parts) > 1:
            banks, families = {c.bank_slug for c in found}, {c.family for c in found}
            for part in parts:
                named = self._find(part)
                if len(named) == 1 and named[0].bank_slug in banks:
                    if named[0].family not in families:
                        families.add(named[0].family)
                        found.append(named[0])
        return found[:limit]

    def _find(self, text: str) -> list[CardFacts]:
        words = self._expand(text)
        named_networks = {v for k, v in NETWORK_WORDS.items() if k in words}
        named_banks = {s for s, need in self._bank_tokens.items() if need and need <= words}
        best: dict[tuple[str, frozenset[str]], tuple[tuple, CardFacts]] = {}
        for card in self.cards:
            distinctive = card.name_tokens - self.common
            generic = card.name_tokens & self.common
            if not distinctive <= words:
                continue
            # A name made only of everyday words and bank names, such as "SBI Elite" or
            # "KVB Gold (SBI)", needs every word plus a bank. "SBI Elite" must not fit "KVB Elite".
            if not distinctive and not (
                generic - _OPTIONAL <= words
                and generic - _OPTIONAL
                and (card.bank_slug in named_banks or generic & self._bank_words)
            ):
                continue
            rank = (
                len(generic & words) - len(generic - words) / 10,
                card.network in named_networks,
                card.issuing,
                card.popular,
                bool(card.return_max),
                -len(card.slug),
            )
            key = (card.bank_slug, distinctive or card.name_tokens)
            if key not in best or rank > best[key][0]:
                best[key] = (rank, card)

        found = [card for _, card in best.values()]
        # In "a purchase on Axis Magnus", Axis Purchase is not the card being asked about.
        distinct_banks = {c.bank_slug for c in found if c.name_tokens - self.common}
        found = [
            c for c in found if c.name_tokens - self.common or c.bank_slug not in distinct_banks
        ]
        # "Burgundy Magnus" also contains "Magnus". Keep the more specific name.
        found = [
            c
            for c in found
            if not any(
                c.bank_slug == o.bank_slug
                and (
                    c.name_tokens < o.name_tokens
                    # "Tata Neu Infinity" also fits "Tata Neu Plus" until you notice that
                    # nobody said Plus.
                    or (
                        c.name_tokens - self.common < o.name_tokens - self.common
                        and not c.name_tokens & self.common & words
                    )
                )
                for o in found
            )
        ]
        # "SBI Elite" is SBI's own card, not "CBI Elite (SBI)".
        if any(c.bank_slug in named_banks for c in found):
            found = [c for c in found if c.bank_slug in named_banks or c.name_tokens - self.common]
        # "HDFC Tata Neu" should not also return SBI's Tata Neu card.
        found = [
            c
            for c in found
            if c.bank_slug in named_banks
            or not any(
                o.bank_slug in named_banks and (o.name_tokens & c.name_tokens) - _GENERIC
                for o in found
            )
        ]
        found.sort(
            key=lambda c: (sum(self._weight[t] for t in c.name_tokens), c.popular, c.issuing),
            reverse=True,
        )
        return found

    # --- Rewards -------------------------------------------------------------

    def estimate(
        self, card: CardFacts, category: Optional[str], words: frozenset[str] = frozenset()
    ) -> Estimate:
        """
        Best return this card gives in a category.

        A row tied to one merchant ("Myntra: 7.5%") does not describe the whole category.
        It is used only when the question names that merchant or no wider row exists, and it
        is labelled "merchant" so an answer can say where it applies.
        """
        base = card.base_row
        if category:
            terms = CATEGORIES[category][1]
            for name in card.exclusions:
                if any(_phrase_in(t, name) for t in terms) and "other than" not in name.lower():
                    return Estimate(0.0, "excluded", f"{name} earns no rewards")
            rows = [
                r
                for r in card.earn_rows
                if r is not base
                and any(_phrase_in(t, f"{r['name']} {r['category']} {r['sub']}") for t in terms)
                # "Online Food & Grocery Delivery" is not online shopping.
                and not (
                    category == "Online Shopping" and {"food", "grocery"} & set(tokens(r["name"]))
                )
            ]
            asked = [r for r in rows if set(tokens(r["merchant"])) & words]
            wide = [r for r in rows if not r["merchant"]]
            if pool := asked or wide or rows:
                row = max(pool, key=lambda r: r["points"] / r["per"])
                basis = "category" if asked or wide else "merchant"
                return self.row_estimate(card, row, basis)
        if base:
            estimate = self.row_estimate(card, base, "base")
            if category is None and estimate.rate and estimate.up_to is None:
                # No spend was named, so the card's better rates belong in the picture too.
                best = max(self._rate(card, r) or 0 for r in card.earn_rows)
                estimate.up_to = best if best > estimate.rate else None
            return estimate
        return Estimate(None, "unknown", "No earn rate is published")

    def row_estimate(self, card: CardFacts, row: dict[str, Any], basis: str) -> Estimate:
        rate, cap = self._rate(card, row), cap_per_month(row["cap"])
        if cap and rate:
            # Caps are in points, so convert at the same value the rate implies.
            cap *= rate / (100 * row["points"] / row["per"])
        # The base rate alone would understate a card whose better rates the source hides.
        hides_more = basis == "base" and card.earn_hidden > 0
        return Estimate(
            rate,
            basis,
            self._label(row),
            row["cap"],
            round(cap, 2) if cap else None,
            is_exact=_is_money(row["unit"]) or card.point_value is not None,
            points_per_100=100 * row["points"] / row["per"],
            up_to=card.return_max if hides_more and rate and card.return_max > rate else None,
        )

    @staticmethod
    def _label(row: dict[str, Any]) -> str:
        return f"{row['name']}: {row['points']:g} {row['unit']} per ₹{row['per']:g}"

    @staticmethod
    def _rate(card: CardFacts, row: dict[str, Any]) -> Optional[float]:
        """
        Estimated return in percent. Cashback is exact. Points are scaled from the card's
        published range, whose low end is roughly the base earn rate. The range sometimes
        assumes a very good redemption, so a point never counts for more than ₹1.
        """
        per_100 = 100 * row["points"] / row["per"]
        if _is_money(row["unit"]):
            return round(per_100, 2)
        if card.point_value:
            return round(per_100 * card.point_value, 2)
        base = card.base_row
        if not base or not base["points"] or card.return_min <= 0:
            return None
        scaled = card.return_min * per_100 / (100 * base["points"] / base["per"])
        return round(min(scaled, card.return_max, per_100), 2)

    # --- Structured search ---------------------------------------------------

    @staticmethod
    def matches(card: CardFacts, f: Filters) -> bool:
        """Whether a card meets every stated need. A missing value never counts as a yes."""
        return (
            (not f.bank_slugs or card.bank_slug in f.bank_slugs)
            and (not f.network or card.network == f.network)
            and (not f.lifetime_free or card.lifetime_free)
            and (
                f.max_fee is None
                or (card.renewal_fee is not None and card.renewal_fee <= f.max_fee)
            )
            and (
                not f.lounge
                or any(
                    (f.lounge == "any" or name.startswith(f.lounge)) and "LOUNGE" in name
                    for name in card.lounges
                )
            )
            and not (f.income and card.salary_income and card.salary_income > f.income)
            and (not f.low_forex or (card.forex is not None and card.forex <= 2))
            and (not f.perk or f.perk in card.perks)
        )

    def search(
        self,
        f: Filters,
        limit: int = 6,
        words: frozenset[str] = frozenset(),
        amount: Optional[float] = None,
        monthly: bool = False,
    ) -> list[tuple[CardFacts, Estimate]]:
        """
        Cards that are open to new applicants and match, best first, one per family.

        "Best" is rewards after the cap, minus the fee: over a year at a monthly spend, or on
        one purchase when a single amount is given.
        """
        spend = amount or TYPICAL_MONTHLY_SPEND
        months = 12 if monthly or not amount else 1
        matches: list[tuple[tuple, CardFacts, Estimate]] = []
        for card in self.cards:
            if not card.issuing or card.is_business != f.business:
                continue
            if card.is_fd != f.fd and (f.fd or not f.lifetime_free):
                continue
            if not self.matches(card, f):
                continue
            estimate = self.estimate(
                card, None if f.category == "International" else f.category, words
            )
            if f.category and estimate.basis == "excluded":
                continue
            reward = (estimate.reward_on(spend) or 0) * months
            # A single-merchant deal is worth less to someone asking about the category.
            if estimate.basis == "merchant":
                # Fuel cards are tied to one brand of pump by nature, and people can pick the pump.
                reward *= 0.8 if f.category == "Fuel" else 0.4
            if estimate.basis == "base" and f.category in UNCERTAIN_AT_BASE:
                reward *= 0.25
            fee = yearly_fee(card, spend * months)
            score = (
                -(card.forex or 0) if f.low_forex or f.category == "International" else 0,
                reward - (_UNKNOWN_FEE if fee is None else fee),
                estimate.basis == "category",
                card.popular,
            )
            matches.append((score, card, estimate))
        matches.sort(key=lambda m: m[0], reverse=True)

        seen: set[str] = set()
        result: list[tuple[CardFacts, Estimate]] = []
        for _, card, estimate in matches:
            if card.family in seen:
                continue
            seen.add(card.family)
            result.append((card, estimate))
            if len(result) == limit:
                break
        return result


def build_facts(card: Any, bank_name: str, bank_slug: str, tabs: dict[str, Any]) -> CardFacts:
    earn = tabs.get("earn-categories") or {}
    earn_data = earn.get("tabData") or {}
    source = earn.get("card") or {}

    def fee(column: str, key: str) -> Optional[float]:
        if key in source and source[key] is None:
            return None
        return getattr(card, column)

    milestones = ((tabs.get("milestones") or {}).get("tabData") or {}).get("mileStoneItems") or []
    waivers = [
        spend
        for m in milestones
        if m.get("renewalFeeWaiver")
        and m.get("milestoneType", "YEAR") == "YEAR"
        and (spend := _float(m.get("spent")))
        and spend > 0
    ]
    rows = [
        {
            "name": r.get("name") or "Base Rewards",
            "category": r.get("category") or "",
            "sub": r.get("subCategory") or "",
            "merchant": r.get("merchant") or "",
            "points": points,
            "per": per,
            "unit": r.get("unit") or "points",
            "cap": (r.get("cap") or "").replace("|", " ") or None,
        }
        for r in earn_data.get("earnRows") or []
        if (points := _float(r.get("points"))) is not None and (per := _float(r.get("per")))
    ]
    perks: dict[str, str] = {}
    benefits = (tabs.get("benefits-and-offers") or {}).get("tabData") or {}
    for r in benefits.get("benefitRows") or []:
        offer = " ".join(
            str(r.get("offer") or r.get("description") or "").replace("|", " ").split()
        )
        if r.get("type") in PERKS.values() and offer:
            perks.setdefault(r["type"], offer[:200])
    bank_words = set(tokens(bank_name))
    plain_name = _NETWORK_SUFFIX.sub("", card.title)
    all_tokens = {t for t in tokens(plain_name) if t not in _NAME_NOISE}
    own = frozenset(all_tokens - bank_words) or frozenset(all_tokens)
    renewal_fee = fee("renewal_fee", "renewalFee")
    joining_fee = fee("joining_fee", "joiningFee")
    if joining_fee is None and renewal_fee == 0:
        joining_fee = 0.0
    return CardFacts(
        id=card.id,
        slug=card.slug,
        title=card.title,
        name=card.title.removesuffix(" Credit Card"),
        bank=bank_name,
        bank_slug=bank_slug,
        joining_fee=joining_fee,
        renewal_fee=renewal_fee,
        waiver_spend=min(waivers) if waivers else None,
        forex=card.forex_markup_percent,
        apr=card.apr_percent,
        return_min=card.return_min_percent or 0.0,
        return_max=card.return_max_percent or 0.0,
        network=card.network_type,
        lounges=list(card.lounge_types or []),
        is_fd=card.is_fd_card,
        is_business=card.is_business_card,
        popular=card.is_popular,
        issuing=card.is_currently_issuing
        and not any(brand in card.slug for brand in _CLOSED_BRANDS),
        best_suited=card.best_suited,
        overview=card.overview_text,
        salary_income=_float(source.get("salaryIncome")),
        min_score=_float(source.get("minCreditScore")),
        points_expiry=str(source["pointsExpiry"]) if source.get("pointsExpiry") else None,
        image=card.card_image_url or card.web_logo_url,
        earn_rows=rows,
        earn_hidden=int(earn_data.get("earnRowsHidden") or 0),
        exclusions=[e["name"] for e in earn_data.get("exclusions") or [] if e.get("name")],
        perks=perks,
        point_value=stated_point_value(
            json.dumps([milestones, benefits, earn_data], ensure_ascii=False)
        ),
        name_tokens=own,
        family=f"{bank_slug}:{' '.join(sorted(own))}",
    )


class CatalogCache:
    """Holds one snapshot per process and refreshes it when it is old."""

    def __init__(self) -> None:
        self._snapshot: Optional[CatalogSnapshot] = None
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        self._loaded_at = 0.0

    def facts_for(self, card: CreditCard) -> tuple[CatalogSnapshot, CardFacts]:
        """One loaded card with its tabs, for code that has no reason to load the whole catalog."""
        if self._snapshot and (facts := self._snapshot.by_id.get(card.id)):
            return self._snapshot, facts
        tabs = {t.tab_name: t.raw_content for t in card.tabs or []}
        bank = card.bank
        facts = build_facts(card, bank.name if bank else "Bank", bank.slug if bank else "", tabs)
        return CatalogSnapshot([facts]), facts

    async def get(self, db: AsyncSession) -> CatalogSnapshot:
        if self._snapshot and time.monotonic() - self._loaded_at < SNAPSHOT_TTL_SECONDS:
            return self._snapshot
        async with self._lock:
            if self._snapshot and time.monotonic() - self._loaded_at < SNAPSHOT_TTL_SECONDS:
                return self._snapshot
            tabs: dict[int, dict[str, Any]] = {}
            tab_rows = await db.execute(
                select(CardTab.card_id, CardTab.tab_name, CardTab.raw_content).where(
                    CardTab.tab_name.in_(("earn-categories", "milestones", "benefits-and-offers"))
                )
            )
            for card_id, tab_name, content in tab_rows:
                tabs.setdefault(card_id, {})[tab_name] = content
            rows = (await db.execute(select(CreditCard, Bank.name, Bank.slug).join(Bank))).all()
            self._snapshot = CatalogSnapshot(
                [build_facts(card, name, slug, tabs.get(card.id, {})) for card, name, slug in rows]
            )
            self._loaded_at = time.monotonic()
            logger.info(f"AI catalog snapshot loaded: {len(rows)} cards.")
            return self._snapshot


catalog_cache = CatalogCache()
