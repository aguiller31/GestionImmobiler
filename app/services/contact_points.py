"""Normalization of phone numbers and email addresses used to match contacts."""

import re

_NON_DIGITS = re.compile(r"\D+")
_EMAIL_RE = re.compile(r"[^\s<>\"',;:()\[\]]+@[^\s<>\"',;:()\[\]]+")


def normalize_phone(value: str | None) -> str:
    """Return digits only, with French numbers expressed as ``33`` + national number.

    ``+33 6 12 34 56 78``, ``0033 6 12 34 56 78``, ``+33 (0)6 12 34 56 78`` and
    ``06 12 34 56 78`` all give ``33612345678``. Other numbers keep their
    international digits (``+1 202 555 0100`` -> ``12025550100``). Withheld or
    malformed numbers (``-1``, ``-2``, ``private``) give an empty string.
    """
    if not value:
        return ""
    raw = value.strip()
    digits = _NON_DIGITS.sub("", raw)
    if len(digits) < 3:
        return ""
    if raw.startswith("+"):
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 10:
        digits = "33" + digits[1:]
    if digits.startswith("330") and len(digits) == 12:
        digits = "33" + digits[3:]
    return digits


def normalize_email(value: str | None) -> str:
    if not value:
        return ""
    return value.strip().strip("<>").strip().casefold()


def extract_emails(value: str | None) -> list[str]:
    """Return the normalized addresses found in a header such as ``To``."""
    if not value:
        return []
    found: list[str] = []
    for match in _EMAIL_RE.findall(value):
        address = normalize_email(match)
        if address and address not in found:
            found.append(address)
    return found
