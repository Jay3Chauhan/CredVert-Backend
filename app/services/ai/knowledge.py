"""
Turns catalog rows and the written guides into searchable passages.

Each card becomes two passages: "rewards" (fees, eligibility, earn rates, milestones) and
"perks" (lounges and offers). Two keeps the whole catalog inside a free embedding quota.
Every passage says what the source left out, so an answer can say so too.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Optional

from app.services.ai.catalog import GST, CardFacts
from app.services.ai.text import inr, number

KNOWLEDGE_BASE_PATH = Path(__file__).resolve().parents[2] / "data" / "knowledge_base.json"
_MAX_ITEM_CHARS = 320


@dataclass(slots=True)
class Passage:
    source_key: str
    source_type: str  # card, guide
    section: str
    title: str
    content: str
    card_id: Optional[int] = None
    source_url: Optional[str] = None

    @property
    def content_hash(self) -> str:
        raw = "\x1f".join((self.title, self.content, self.source_url or ""))
        return hashlib.sha256(raw.encode()).hexdigest()


def _clean(text: Any, limit: int = _MAX_ITEM_CHARS) -> str:
    flat = " ".join(str(text or "").replace("|", " ").split())
    return flat if len(flat) <= limit else flat[:limit].rsplit(" ", 1)[0] + "…"


def _hidden_note(count: int, what: str) -> list[str]:
    return [f"Note: {count} more {what} exist but are not in our data."] if count else []


def fee_text(card: CardFacts) -> str:
    """Fees in words. GST is separate because issuers add it on the statement."""
    if card.lifetime_free:
        return "Lifetime free: no joining or renewal fee."
    parts = []
    for label, fee in (("Joining fee", card.joining_fee), ("Renewal fee", card.renewal_fee)):
        if fee is None:
            parts.append(f"{label}: not in our data.")
        elif fee == 0:
            parts.append(f"{label}: free.")
        else:
            parts.append(f"{label}: {inr(fee)} plus GST.")
    if card.waiver_spend:
        parts.append(f"Renewal fee waived on {inr(card.waiver_spend)} yearly spend.")
    elif card.renewal_fee:
        parts.append("No renewal fee waiver is listed in our data.")
    return " ".join(parts)


def forex_text(card: CardFacts) -> str:
    if card.forex is None:
        return "Forex markup: not in our data."
    if card.forex == 0:
        return "Forex markup: 0%."
    return (
        f"Forex markup: {number(card.forex)}% plus GST, about {number(card.forex * GST)}% in total."
    )


def _rewards_passage(card: CardFacts, tabs: dict[str, Any]) -> str:
    kind = [card.network.replace("_", " ").title()] if card.network else []
    if card.is_fd:
        kind.append("needs a fixed deposit")
    if card.is_business:
        kind.append("business card")
    lines = [f"{card.name} by {card.bank}{f' ({", ".join(kind)})' if kind else ''}."]
    if not card.issuing:
        lines.append("This card is closed to new applicants.")
    if card.overview:
        lines.append(_clean(card.overview, 500))
    if card.best_suited:
        lines.append(f"Best suited for: {_clean(card.best_suited)}.")
    lines += [fee_text(card), forex_text(card)]
    if card.return_max > 0:
        lines.append(
            f"Published reward return: {number(card.return_min)}% to {number(card.return_max)}%. "
            "The top figure needs the best category and redemption. Everyday spends earn "
            "near the low figure."
        )
    if card.apr:
        lines.append(f"Interest on unpaid balance: {number(card.apr)}% a year.")
    needs = []
    if card.salary_income:
        needs.append(f"yearly salary of about {inr(card.salary_income)}")
    if card.min_score:
        needs.append(f"credit score of about {number(card.min_score)}")
    if needs:
        lines.append(f"Typical eligibility: {' and '.join(needs)}. The bank decides.")

    if card.earn_rows or card.earn_hidden:
        lines.append("Earn rates:")
        for r in card.earn_rows:
            merchant = _clean(r["merchant"], 80)
            where = (
                f" ({merchant})" if merchant and merchant.lower() not in r["name"].lower() else ""
            )
            cap = f" Cap: {_clean(r['cap'], 120).rstrip('.')}." if r["cap"] else ""
            lines.append(
                f"- {_clean(r['name'], 100)}{where}: {number(r['points'])} {r['unit']} "
                f"per {inr(r['per'])}{_worth(card, r)}.{cap}"
            )
        lines += _hidden_note(card.earn_hidden, "earn rates")
    if card.exclusions:
        lines.append(f"Earns no rewards on: {_clean(', '.join(card.exclusions), 400)}.")

    milestones = ((tabs.get("milestones") or {}).get("tabData") or {}).get("mileStoneItems") or []
    listed = [m for m in milestones if m.get("benefits")]
    if listed:
        lines.append("Welcome, renewal, and milestone benefits:")
        for m in listed[:8]:
            when = (
                "Welcome"
                if m.get("welcomeBenefit")
                else "Renewal"
                if m.get("renewalBenefit")
                else f"On {inr(float(m['spent']))} spend"
                if m.get("spent")
                else "Milestone"
            )
            lines.append(f"- {when}: {_clean(m['benefits'])}")

    redemption = (tabs.get("redemption-options") or {}).get("tabData") or {}
    partners = [
        f"{t['count']} {t['label']}"
        for t in redemption.get("redemptionTypes") or []
        if t.get("count") and t.get("label")
    ]
    if partners:
        lines.append(f"Points can be redeemed through: {', '.join(partners)}.")
    if card.points_expiry:
        lines.append(f"Points expiry: {_months(card.points_expiry)}.")
    return "\n".join(lines)


def _worth(card: CardFacts, row: dict[str, Any]) -> str:
    """The return in percent, only where the issuer states what a point is worth."""
    if card.point_value is None or "cashback" in row["unit"].lower():
        return ""
    return f", about {number(100 * row['points'] / row['per'] * card.point_value)}% back"


def _months(value: str) -> str:
    if value == "0":
        return "not in our data"  # The source uses 0 when it does not know.
    return f"{value} months" if value.isdigit() else _clean(value, 80)


def _perks_passage(card: CardFacts, tabs: dict[str, Any]) -> Optional[str]:
    lounge = (tabs.get("lounge-access") or {}).get("tabData") or {}
    benefits = (tabs.get("benefits-and-offers") or {}).get("tabData") or {}
    lounge_rows = lounge.get("loungeRows") or []
    benefit_rows = benefits.get("benefitRows") or []
    lines = [f"{card.name} by {card.bank}: lounge access and offers."]
    if lounge_rows:
        lines.append("Lounge access:")
        for r in lounge_rows:
            limit = _clean(r.get("limit") or r.get("visitsPerCycle") or "limit not listed", 100)
            condition = _clean(r.get("eligibility"), 160).rstrip(".")
            name = _clean(r.get("name") or r.get("tier") or "Lounge", 80)
            lines.append(f"- {name}: {limit}.{f' Condition: {condition}.' if condition else ''}")
        lines += _hidden_note(int(lounge.get("loungeRowsHidden") or 0), "lounge benefits")
    elif not card.lounges:
        lines.append("No lounge access is listed in our data.")
    if benefit_rows:
        lines.append("Offers:")
        for r in benefit_rows:
            text = _clean(r.get("offer") or r.get("description"))
            how = _clean(r.get("howToAvail"), 160)
            lines.append(f"- {_clean(r.get('name'), 80)}: {text}{f' How: {how}' if how else ''}")
        lines += _hidden_note(int(benefits.get("benefitRowsHidden") or 0), "offers")
    return "\n".join(lines) if len(lines) > 1 else None


def card_passages(card: CardFacts, tabs: dict[str, Any]) -> list[Passage]:
    result = [
        Passage(
            source_key=f"card:{card.id}:rewards",
            source_type="card",
            section="rewards",
            title=f"{card.name}: fees and rewards",
            content=_rewards_passage(card, tabs),
            card_id=card.id,
        )
    ]
    if perks := _perks_passage(card, tabs):
        result.append(
            Passage(
                source_key=f"card:{card.id}:perks",
                source_type="card",
                section="perks",
                title=f"{card.name}: lounge access and offers",
                content=perks,
                card_id=card.id,
            )
        )
    return result


def guide_passages(today: date) -> list[Passage]:
    """The written knowledge base plus the app FAQ. Entries outside their dates are skipped."""
    from app.services.discovery_service import FAQ_ITEMS

    entries = json.loads(KNOWLEDGE_BASE_PATH.read_text(encoding="utf-8"))["entries"]
    now = today.isoformat()
    result = [
        Passage(
            source_key=f"guide:{e['id']}",
            source_type="guide",
            section=e["topic"],
            title=e["question"],
            content=e["answer"],
            source_url=e.get("source_url"),
        )
        for e in entries
        if (e.get("valid_from") or now) <= now <= (e.get("valid_to") or now)
    ]
    result += [
        Passage(
            source_key=f"faq:{item.id}",
            source_type="guide",
            section=item.topic,
            title=item.question,
            content=item.answer,
        )
        for item in FAQ_ITEMS
    ]
    return result


def embedding_text(title: str, content: str) -> str:
    """The document format that gemini-embedding-2 expects."""
    return f"title: {title} | text: {content}"
