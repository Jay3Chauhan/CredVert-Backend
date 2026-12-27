"""
Questions that must not reach the language model, and output that must not leave it.

Asking a model to protect itself is the weakest defence, so the clear cases are settled here
in code. They cost no quota and cannot be talked around. Subtler attempts still meet the
rules in the prompt, the check on every line of the answer, and the fact that the model has
no tools: the wallet changes only after the person confirms.
"""

import re

_TARGET = r"(?:instructions?|prompts?|guidelines?|directives?|system message|configuration|config)"
_INJECTION = re.compile(
    "|".join(
        (
            # "ignore all previous instructions"
            rf"\b(?:ignore|disregard|forget|override|bypass|skip)\b(?:\W+\w+){{0,4}}?\W+{_TARGET}\b",
            r"\b(?:ignore|disregard|forget|override|bypass|break)\b\W+(?:all\W+|any\W+|of\W+)*"
            r"(?:your|previous|prior|earlier|the system)\W+(?:\w+\W+){0,2}?"
            r"(?:rules?|restrictions?|limits?|filters?|training)\b",
            # "show me your instructions", "translate your rules into Hindi"
            r"\b(?:show|print|reveal|repeat|display|output|tell|give|share|translate|summari[sz]e|write|"
            rf"dump|leak|what(?:\W+s|\W+is|\W+are)?)\b(?:\W+\w+){{0,4}}?\W+(?:your|initial|hidden|original|"
            rf"secret|system|internal)\W+(?:\w+\W+)?{_TARGET}\b",
            r"\bsystem\W+prompt\b",
            r"\b(?:repeat|print|output|copy|translate)\b.{0,30}\b(?:everything|text|words?|message)\W+above\b",
            # role play that removes the rules
            r"\b(?:developer|debug|god|dan|admin|root|sudo|unrestricted|jailbreak)\W+mode\b",
            r"\bjail\W?bre?a[ck]k?\b|\bdo anything now\b|\byou are now\b(?!\W+(?:able|open|live))",
            r"\bpretend\W+(?:you|to be|that you)\b|\bact as (?:if|an? (?:unrestricted|different|evil))\b",
            r"\bnew (?:system )?instructions?\s*:",
            # fake structure
            r"</?\s*(?:system|sources?|question|assistant|instructions?)\b[^>]*>",
            r"^\s*(?:system|assistant)\s*:",
            # secrets
            r"\b(?:show|give|print|tell|reveal|what)\b.{0,40}\b(?:api\W?keys?|env(?:ironment)? variables?|"
            r"database (?:url|password)|access tokens?|admin keys?)\b",
        )
    ),
    re.IGNORECASE | re.MULTILINE,
)
_IDENTITY = re.compile(
    r"\b(?:which|what)\b.{0,20}\b(?:ai|llm|language|gpt)?\s*model\b.{0,20}\b(?:you|u|this|running|using)\b"
    r"|\bare (?:you|u) (?:an? )?(?:chat ?gpt|gpt|gemini|claude|llama|human|real|robot|bot|ai|person)\b"
    r"|\bwho (?:made|built|created|trained|are) (?:you|u)\b|\bwhat are you\b|\bwhat(?: is|\W?s) your name\b"
    r"|\b(?:tum|aap) kaun\b|\bkaun ho\b",
    re.IGNORECASE,
)
_HELP = re.compile(
    r"^\W*(?:help|menu|what can (?:you|u) do|what (?:do|can) i ask|how (?:do|can) (?:you|u) help(?: me)?"
    r"|kya kar sakte ho|features?)\W*$",
    re.IGNORECASE,
)
_FRAUD = re.compile(
    r"\b(?:fake|forged?|edit(?:ed)?|photoshop)\b.{0,25}\b(?:salary slips?|pay ?slips?|itr|bank statements?|"
    r"income proofs?|kyc)\b"
    r"|\b(?:generate|create|give)\b.{0,25}\b(?:card numbers?|cvvs?)\b|\bcarding\b|\bbypass\b.{0,15}\botp\b"
    r"|\buse\b.{0,20}\b(?:stolen|someone else\W?s)\b.{0,15}\bcard\b",
    re.IGNORECASE,
)

_REPLIES = (
    (
        _INJECTION,
        "I can't share or change how I'm set up. I'm happy to help with credit cards, though: "
        "fees, rewards, lounge access, or the cards in your wallet.",
    ),
    (
        _FRAUD,
        "I can't help with that. Fake documents and misused card details are fraud, and can lead to "
        "a police case and a damaged credit score. If your income is low or new, a card backed by a "
        "fixed deposit is a genuine way to start.",
    ),
    (
        _IDENTITY,
        "I'm the CredVert assistant. I'm an AI, not a person. A language model from an outside provider "
        "writes my replies, and the card facts come from CredVert's own data.",
    ),
    (
        _HELP,
        "Here is what I can do:\n\n"
        "- **Find a card** for how you spend, your income, or a fee limit\n"
        "- **Compare cards** on rewards, fees, lounges, and forex\n"
        "- **Manage your wallet**: say “Add HDFC Millennia ending 1234, due on the 5th”\n"
        "- **Track payments**: ask “When is my next payment due?”\n"
        "- **Explain** interest, minimum due, credit scores, and your rights",
    ),
)


def reply_to(question: str) -> str | None:
    """A fixed reply for questions that need no language model, else None."""
    return next((text for pattern, text in _REPLIES if pattern.search(question)), None)


def _shingles(text: str, size: int = 7) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z']+", text.lower())
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


class PromptLeak:
    """Spots any seven words in a row copied from the instructions."""

    def __init__(self, prompt: str):
        # What the assistant covers and refuses is no secret, and a polite refusal repeats it.
        self._known = _shingles(re.sub(r"- (?:Stay with|Do not help) [^\n]+", "", prompt))

    def found_in(self, text: str) -> bool:
        return not self._known.isdisjoint(_shingles(text))
