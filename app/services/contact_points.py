"""Normalization of phone numbers and email addresses used to match contacts."""

import re

_NON_DIGITS = re.compile(r"\D+")
_EMAIL_RE = re.compile(r"[^\s<>\"',;:()\[\]]+@[^\s<>\"',;:()\[\]]+")


_PHONE_PREFIX = re.compile(r"^(?:tel|tél|phone|mobile|fixe)\s*[:.]?\s*", re.IGNORECASE)
_TRAILING_DECIMAL = re.compile(r"^(\+?\d+)\.0+$")


def normalize_phone(value: str | None) -> str:
    """Return the E.164 digits (without ``+``) used to match contacts.

    Spaces, dashes, dots, slashes and parentheses are ignored. ``+33 6 12 34 56 78``,
    ``0033 6 12 34 56 78``, ``+33 (0)6 12 34 56 78``, ``06.12.34.56.78``,
    ``tel:+33612345678`` and ``6 12 34 56 78`` (leading zero lost by a spreadsheet)
    all give ``33612345678``. Other numbers keep their international digits
    (``+1 202 555 0100`` -> ``12025550100``). Withheld or malformed numbers
    (``-1``, ``-2``, ``private``) give an empty string.
    """
    if not value:
        return ""
    raw = _PHONE_PREFIX.sub("", str(value).strip().strip("\"'")).strip()
    raw = _TRAILING_DECIMAL.sub(r"\1", raw)  # "612345678.0" exported by spreadsheets
    raw = raw.replace("(0)", "")
    international = raw.lstrip("( ").startswith("+")
    digits = _NON_DIGITS.sub("", raw)
    if len(digits) < 3:
        return ""
    if international:
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 10:
        digits = "33" + digits[1:]
    elif len(digits) == 9 and digits[0] in "123456789":
        digits = "33" + digits  # French national number without its leading 0
    if digits.startswith("330") and len(digits) == 12:
        digits = "33" + digits[3:]
    return digits


def format_phone_e164(value: str | None) -> str:
    """``+33612345678`` for display/links, empty when the number is unusable."""
    digits = normalize_phone(value)
    return f"+{digits}" if digits else ""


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
