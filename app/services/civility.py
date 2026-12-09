"""A contact's gender and how letters and e-mails address them: « Madame », « Monsieur », or
« Madame, Monsieur » when the gender is unknown or other."""

from sqlalchemy.orm import object_session

from app.models import Contact

FEMALE, MALE, OTHER, UNKNOWN = "female", "male", "other", "unknown"
GENDERS = {UNKNOWN: "Non renseigné", FEMALE: "Femme", MALE: "Homme", OTHER: "Autre"}
TITLES = {FEMALE: "Madame", MALE: "Monsieur"}


def clean(value: str | None) -> str:
    """A stored gender: one of GENDERS, anything else being unknown (« F », « Femme » accepted)."""
    text = (value or "").strip().lower()
    aliases = {"f": FEMALE, "femme": FEMALE, "madame": FEMALE, "mme": FEMALE,
               "m": MALE, "h": MALE, "homme": MALE, "monsieur": MALE, "m.": MALE,
               "o": OTHER, "autre": OTHER, "u": UNKNOWN, "inconnu": UNKNOWN, "non renseigné": UNKNOWN}
    text = aliases.get(text, text)
    return text if text in GENDERS else UNKNOWN


def label(gender: str | None) -> str:
    return GENDERS[clean(gender)]


def title(gender: str | None) -> str:
    """« Madame », « Monsieur » or nothing."""
    return TITLES.get(clean(gender), "")


def addressed(name: str, gender: str | None) -> str:
    """« Madame Léa Martin »; the name alone when the gender is not known (or other)."""
    name = (name or "").strip()
    prefix = title(gender)
    return f"{prefix} {name}".strip() if name else prefix


def salutation(gender: str | None) -> str:
    """The opening of a formal letter: « Madame, », « Monsieur, » or « Madame, Monsieur, »."""
    return f"{title(gender) or 'Madame, Monsieur'},"


def closing_address(gender: str | None) -> str:
    """The person addressed in the closing: « Madame », « Monsieur » or « Madame, Monsieur »."""
    return title(gender) or "Madame, Monsieur"


def agree(gender: str | None, masculine: str, feminine: str, either: str | None = None) -> str:
    """A word agreed with the gender: né / née / né(e)."""
    gender = clean(gender)
    if gender == FEMALE:
        return feminine
    if gender == MALE:
        return masculine
    return either if either is not None else f"{masculine}({feminine[len(masculine):]})" \
        if feminine.startswith(masculine) else f"{masculine} / {feminine}"


def contact_of(person) -> Contact | None:
    """The contact of a tenant, candidate or guarantor (by its contact_id), or the contact itself."""
    if person is None:
        return None
    if isinstance(person, Contact):
        return person
    contact_id = getattr(person, "contact_id", None)
    session = object_session(person) if contact_id else None
    return session.get(Contact, contact_id) if session is not None else None


def gender_of(person) -> str:
    contact = contact_of(person)
    return clean(contact.gender) if contact is not None else UNKNOWN


def called(person, name: str | None = None) -> str:
    """How to greet someone: « Madame Martin » (or « Madame Léa Martin » without a last name), the
    name alone when the gender is not known."""
    contact = contact_of(person)
    name = (name if name is not None else getattr(person, "name", None) or getattr(person, "display_name", "") or "").strip()
    gender = clean(contact.gender) if contact is not None else UNKNOWN
    if not title(gender):
        return name
    last = (contact.last_name or "").strip() if contact is not None else ""
    return addressed(last or name, gender)
