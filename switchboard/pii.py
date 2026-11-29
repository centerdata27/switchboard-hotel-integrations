"""Remove guest personal data before anything leaves Switchboard."""

from __future__ import annotations

import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"\+?\d[\d ()-]{8,}\d")
CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def redact(text: str, known_names: list[str] | None = None) -> tuple[str, int]:
    """Return (clean_text, number_of_redactions).

    Order matters: cards first (so their digits are not mistaken for phones),
    then emails, phones, and finally names we know from structured fields.
    """
    count = 0

    def card_sub(m: re.Match) -> str:
        nonlocal count
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            count += 1
            return "[card]"
        return m.group(0)

    text = CARD.sub(card_sub, text)

    def sub(pattern: re.Pattern, label: str, s: str) -> str:
        nonlocal count
        s, n = pattern.subn(label, s)
        count += n
        return s

    text = sub(EMAIL, "[email]", text)
    text = sub(PHONE, "[phone]", text)
    for name in known_names or []:
        if not name:
            continue
        for part in [name] + name.split():
            if len(part) < 3:
                continue
            text, n = re.subn(rf"\b{re.escape(part)}\b", "[guest]", text)
            count += n
        text = re.sub(r"\[guest\](\s+\[guest\])+", "[guest]", text)
    return text, count
