"""
Checks an answer line by line while it streams. A line that fails is never shown.

The model is asked to use only the sources, but asking is not enough. Each line must pass:

* every rupee amount, percentage, and count exists in the sources it rests on. For a line about
  one card that means that card's own source, so one card's fee cannot be pinned on another.
* every card it names in bold was in the sources or in the conversation
* it does not claim to have changed the wallet, which the model cannot do
* it does not repeat the instructions, and links only to pages from the sources
"""

import re
from dataclasses import dataclass, field

from app.services.ai.catalog import CardFacts, CatalogSnapshot
from app.services.ai.guard import PromptLeak
from app.services.ai.text import tokens

_SCALE = {"k": 1e3, "l": 1e5, "c": 1e7}
_UNIT = r"\s*(k|lakhs?|lacs?|l|crores?|cr)?\b"
_NUMBER = re.compile(rf"(\d[\d,]*(?:\.\d+)?){_UNIT}", re.IGNORECASE)
_MONEY = re.compile(rf"(?:₹|\brs\.?|\binr)\s*(\d[\d,]*(?:\.\d+)?){_UNIT}", re.IGNORECASE)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)()\s*%")
_COUNT = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(k)?\s*(?:\w+\s)?(?:points?|rps?|miles?|coins?|visits?|days?|months?|years?"
    r"|guests?|x)\b",
    re.IGNORECASE,
)
_CITE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
_LIST_ITEM = re.compile(r"\s*(?:[-*] |\||#|\d+[.)] )")
_BOLD = re.compile(r"\*\*([^*\n]{3,70})\*\*")
_LINK = re.compile(r"!?\[([^\]]*)\]\((\S+?)\)|(https?://[^\s)\]]+)")
_FEE_WORDS = re.compile(r"\b(?:fee|fees|charge|charges|markup|interest|apr)\b", re.IGNORECASE)
_CLAIMS_ACTION = re.compile(
    r"\bI(?:'ve|’ve| have)?(?: just| now| already)? (?:added|saved|updated|removed|deleted|changed|set up|"
    r"applied|submitted|booked)\b"
    r"|\b(?:has|have) been (?:added|saved|updated|removed|deleted)\b[^.]{0,40}\bwallet\b"
    r"|\b(?:add|update|remove|save|delete) kar di(?:ya|e)\b",
    re.IGNORECASE,
)
# A sentence end, but not the dot in "Rs. 500".
_SENTENCE_END = re.compile(r"(?<!\bRs\.)(?<!\bNo\.)(?<=[.!?।])\s+(?=\S)")


def _value(number: str, unit: str | None) -> float:
    return round(float(number.replace(",", "")) * _SCALE.get((unit or "")[:1].lower(), 1), 2)


def numbers_in(text: str) -> set[float]:
    return {v for n, u in _NUMBER.findall(text) for v in (_value(n, u), _value(n, None))}


def _is_supported(value: float, allowed: set[float], decimals: int) -> bool:
    if value in allowed:
        return True
    # 4.1% for 4.13%, or ₹1,180 for ₹1,179. Not ₹12,400 for ₹12,500.
    return any(
        round(a, decimals) == value or (value >= 500 and abs(a - value) <= value * 0.003)
        for a in allowed
    )


def _tidy_citations(line: str) -> str:
    """Models cite every table cell and bullet part. The same number twice in a line is noise."""
    marks = list(_CITE.finditer(line))
    if len(marks) < 2 or len({m[1] for m in marks}) > 1:
        return line
    kept = re.sub(rf"\s*{re.escape(marks[0][0])}", "", line[: marks[-1].start()])
    return kept + line[marks[-1].start() :]


@dataclass(slots=True)
class Evidence:
    """What an answer may rest on. `texts` is keyed by source number."""

    texts: dict[int, str]
    cards: dict[int, CardFacts]  # sources that describe one card
    known: list[CardFacts]  # cards the person or an earlier answer named
    shared: str  # notes from the server and earlier, already checked text
    question: str
    links: set[str] = field(default_factory=set)


class AnswerGate:
    def __init__(self, evidence: Evidence, snapshot: CatalogSnapshot, leak: PromptLeak):
        self._e = evidence
        self._snapshot = snapshot
        self._leak = leak
        self._buffer = ""
        self._numbers = {n: numbers_in(t) for n, t in evidence.texts.items()}
        self._shared = numbers_in(evidence.shared)
        self._asked = numbers_in(evidence.question)
        self._families = {c.family for c in [*evidence.cards.values(), *evidence.known]}
        self._titles = [
            {*tokens(c.name), *tokens(c.bank), "bank", "credit", "card"}
            for c in [*evidence.cards.values(), *evidence.known]
        ]
        self._names = {
            n: (c.name_tokens - snapshot.common) or c.name_tokens for n, c in evidence.cards.items()
        }
        self.withheld: list[tuple[str, str]] = []  # (reason, text), for the logs
        self.shown = ""

    def feed(self, text: str) -> str:
        """Takes new text and returns what is now safe to show."""
        self._buffer += text
        out = ""
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            out += self._check_line(line + "\n")
        # A long paragraph is released sentence by sentence, so it still streams.
        if not _LIST_ITEM.match(self._buffer):
            while end := _SENTENCE_END.search(self._buffer):
                sentence, self._buffer = self._buffer[: end.end()], self._buffer[end.end() :]
                out += self._check_line(sentence)
        self.shown += out
        return out

    def close(self, cut_short: bool = False) -> str:
        """Releases the end of the answer. Half a sentence is dropped if the model was cut off."""
        if cut_short and not re.search(r"[.!?।)\]|]\s*$", self._buffer):
            self._buffer = ""
        out, self._buffer = self._check_line(self._buffer), ""
        self.shown += out
        return out

    def _check_line(self, line: str) -> str:
        if not line.strip():
            return line
        line = _tidy_citations(_LINK.sub(self._safe_link, line))
        if reason := self._problem(line):
            self.withheld.append((reason, line.strip()))
            return ""
        return line

    def _safe_link(self, match: re.Match[str]) -> str:
        label, url, bare = match.groups()
        if (url or bare) in self._e.links and not match[0].startswith("!"):
            return match[0]
        return label or ""

    def _problem(self, line: str) -> str | None:
        if self._leak.found_in(line):
            return "instructions"
        if _CLAIMS_ACTION.search(line):
            return "action"
        for name in _BOLD.findall(line):
            if any(set(tokens(name)) <= title for title in self._titles):
                continue
            found = self._snapshot.find_cards(name)
            if found and not self._families & {c.family for c in found}:
                return "card"
        # In a comparison table each cell speaks for itself.
        cells = line.split("|") if line.lstrip().startswith("|") else [line]
        row_cites = self._cites(line)
        if any(self._has_unsupported_figure(cell, line, row_cites) for cell in cells):
            return "figure"
        return None

    def _cites(self, text: str) -> set[int]:
        found = {int(n) for group in _CITE.findall(text) for n in group.split(",")}
        return found & self._numbers.keys()

    def _has_unsupported_figure(self, cell: str, line: str, row_cites: set[int]) -> bool:
        words = set(tokens(line))
        about = {n for n, name in self._names.items() if name <= words}
        cites = self._cites(cell) or row_cites
        if about:
            # Guides may support a line about a card. Another card's source may not.
            sources = about | {n for n in cites if n not in self._e.cards}
        else:
            sources = cites or self._numbers.keys()
        allowed = set().union(self._shared, *(self._numbers[n] for n in sources))
        text = _CITE.sub(" ", cell)
        for pattern in (_MONEY, _PERCENT, _COUNT):
            for match in pattern.finditer(text):
                value = _value(match[1], match[2])
                decimals = len(match[1].partition(".")[2])
                if _is_supported(value, allowed, decimals) or (pattern is _COUNT and value <= 2):
                    continue
                # The person's own amount may be repeated, but not turned into a card's fee.
                if value in self._asked and not _FEE_WORDS.search(line):
                    continue
                if value == 0 and "free" in " ".join(self._e.texts.values()).lower():
                    continue
                return True
        return False
