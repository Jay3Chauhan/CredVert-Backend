"""Text helpers: redacting personal data, normalising, and tokenising."""

import re
import unicodedata

_REDACTIONS: list[tuple[str, re.Pattern[str]]] = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    # 13-19 unbroken digits, or the usual 4-4-4-4 and Amex 4-6-5 groupings. Plain spaced
    # amounts such as "5000 10000 15000" must survive, so arbitrary spacing is not matched.
    (
        "card_number",
        re.compile(
            r"(?<!\d)(?:\d{13,19}|\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{1,7}|\d{4}[ -]\d{6}[ -]\d{5})(?!\d)"
        ),
    ),
    (
        "expiry",
        re.compile(
            r"\b(?:exp(?:iry|ires)?|valid (?:thru|till|upto))\b[^\d\n]{0,12}\d{1,2}\s*[/-]\s*\d{2,4}\b",
            re.IGNORECASE,
        ),
    ),
    ("aadhaar", re.compile(r"(?<!\d)(?:\d{12}|\d{4}[ -]\d{4}[ -]\d{4})(?!\d)")),
    ("phone", re.compile(r"(?<!\d)(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)")),
    ("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)),
    ("cvv", re.compile(r"\b(?:cvv2?|cvc)\b[^\d\n]{0,12}\d{3,4}\b", re.IGNORECASE)),
    ("otp", re.compile(r"\b(?:otp|m?pin|passcode)\b[^\d\n]{0,12}\d{4,8}\b", re.IGNORECASE)),
]

STOPWORDS = frozenset(
    """a about all also am an and any are as at be best between by can card cards credit do does
    for from get give good has have how i if in is it its me my of on or please should show tell
    than that the their them then there these this to use want was what when where which who why
    will with would you your vs versus compare better hai kya ka ki ke ko mein se aur kaun konsa
    kaunsa mujhe batao""".split()
)


_INVISIBLE = re.compile(
    r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\x00-\x08\x0b-\x1f\x7f]"
)


def clean(text: str) -> str:
    """
    One plain form of the text. Hidden characters, full-width letters, and other scripts'
    digits would otherwise slip past the redaction and the prompt-injection checks.
    """
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    return re.sub(r"\d", lambda m: str(unicodedata.digit(m[0])), text).strip()


def last4_of_card_number(text: str) -> str | None:
    """The part of a full card number that is safe to keep."""
    match = _REDACTIONS[1][1].search(text)
    return re.sub(r"\D", "", match[0])[-4:] if match else None


def redact(text: str) -> tuple[str, list[str]]:
    """Replaces personal data with a label. Returns the safe text and what was found."""
    found: list[str] = []
    for label, pattern in _REDACTIONS:
        text, count = pattern.subn(f"[{label} removed]", text)
        if count:
            found.append(label)
    return text, found


def normalize(text: str) -> str:
    return " ".join(re.sub(r"[^\w₹%.+&]+", " ", text.lower()).split())


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def keywords(text: str) -> list[str]:
    """Distinct search terms, in order."""
    return list(dict.fromkeys(t for t in tokens(text) if t not in STOPWORDS and len(t) > 1))


def inr(amount: float) -> str:
    """Indian digit grouping: 1250000 -> ₹12,50,000."""
    whole = str(int(round(abs(amount))))
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while head:
            groups.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join(groups + [tail])
    return f"{'-' if amount < 0 else ''}₹{whole}"


def number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")
