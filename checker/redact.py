"""Privacy guard: mask personal identifiers BEFORE any text is sent to an LLM.

Dollar amounts and spoken dates like "December 15th" are kept, because the
rules need them. Masked: phone numbers, SSNs, emails, written dates of birth,
long account numbers, card/account last-4s and ZIP codes given for verification.
"""
from __future__ import annotations

import re

from .transcript import Turn

_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "[EMAIL]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
    (re.compile(r"(?:\+?1[\s-]?)?\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b"), "[PHONE]"),
    (re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"), "[DATE]"),
    (re.compile(r"(?<![$\d,.])\b\d{7,19}\b"), "[ACCOUNT_NO]"),
    (re.compile(r"(ending in|last four[^.?!]*?(?:is|are)?)\s*\d{4}\b", re.I), r"\1 [LAST4]"),
]

# Short numeric answers right after a verification question (DOB, SSN-4, ZIP)
_VERIFY_Q = re.compile(r"(date of birth|last four|zip code|social security)", re.I)
_SHORT_NUMERIC = re.compile(r"^\s*[\d/ -]{4,12}\.?\s*$")


def redact_text(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact_turns(turns: list[Turn]) -> tuple[list[Turn], int]:
    """Returns new turns and the number of masked items."""
    out: list[Turn] = []
    count = 0
    prev_text = ""
    for t in turns:
        new = redact_text(t.text)
        if _VERIFY_Q.search(prev_text) and _SHORT_NUMERIC.match(new):
            new = "[VERIFICATION_ANSWER]"
        count += new.count("[") - t.text.count("[")
        out.append(Turn(t.index, t.start, t.speaker, new))
        prev_text = t.text
    return out, count
