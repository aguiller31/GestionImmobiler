"""Display formatting shared by every template environment (French conventions)."""

from jinja2 import Environment


def euros(cents: int | None) -> str:
    """1234567 -> "12 345,67" (French formatting, narrow no-break space)."""
    if cents is None:
        return "—"
    sign = "-" if cents < 0 else ""
    units, rest = divmod(abs(cents), 100)
    return f"{sign}{units:,}".replace(",", " ") + f",{rest:02d}"


def decimal_fr(value: float | int | None, digits: int = 2) -> str:
    """12.5 -> "12,50"; used for percentages and rates."""
    if value is None:
        return "—"
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def number_fr(value: float | int | None) -> str:
    """28.0 -> "28", 96.5 -> "96,5": surfaces and quantities, without useless decimals."""
    if value is None:
        return "—"
    text = f"{value:,.2f}".rstrip("0").rstrip(".")
    return text.replace(",", "\u202f").replace(".", ",")


def plural(count: int | None, singular: str, plural_form: str | None = None) -> str:
    """3 -> "3 documents", 1 -> "1 document": French plural (0 and 1 take the singular)."""
    count = count or 0
    word = singular if abs(count) < 2 else (plural_form or singular + "s")
    return f"{count} {word}"


def s(count: int | None) -> str:
    """The plural ending for words agreeing with ``count``: f"{n} objet{s(n)} ajouté{s(n)}"."""
    return "s" if abs(count or 0) >= 2 else ""


def register_filters(env: Environment) -> None:
    env.filters["euros"] = euros
    env.filters["decimal_fr"] = decimal_fr
    env.filters["number_fr"] = number_fr
    env.filters["plural"] = plural
    from app.config import settings

    env.globals["app_version"] = settings.version
    from app.services import demo

    env.globals["demo_mode"] = demo.active
    from app.services import contact_roles, identity  # local import: they import models

    env.globals["display_name"] = identity.display_name
    env.globals["role_label"] = contact_roles.role_label
    env.globals["gmail_address"] = identity.gmail_address
    env.globals["role_is_former"] = contact_roles.is_former
    env.globals["landlord_lines"] = identity.landlord_lines
    env.globals["entity_of"] = identity.entity_of
    env.globals["tenant_address"] = identity.tenant_address
    from app.services import signature

    env.globals["signature_url"] = signature.url
    env.globals["signature_offered"] = signature.offered
    from app.services.properties import features as property_features

    env.globals["property_features"] = property_features
    from app.services import rent_control

    env.globals["rent_cap"] = rent_control.cap_cents
    env.globals["rent_excess"] = rent_control.excess_cents
