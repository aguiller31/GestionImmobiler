"""Share of an expense that reduces the taxable rental income.

Each expense has a rate in basis points (10 000 = 100 %), typed by the landlord or, when left
empty, chosen from its category and the property's regime:

- unfurnished, real regime (revenus fonciers, form 2044): repairs, maintenance and improvement
  works, condo fees, property tax, insurance, management fees and loan costs are deductible.
  Recoverable charges are paid back by the tenant, so they are not. Utilities and « Autre » are
  not deductible by default: construction or enlargement works, a vacant home's own bills, or
  personal expenses are not, and an expense that is must be given its rate;
- furnished (LMNP, real regime): every expense made for the rental is deductible, recoverable
  charges included (the charges received count in the receipts). Large works and furniture are
  depreciated rather than deducted: give them a rate of 0 % and enter them as assets.

Micro regimes (micro-foncier, micro-BIC) ignore the expenses: a flat allowance replaces them.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from app.models import ExpenseCategory

FULL = 10_000

UNFURNISHED = {
    ExpenseCategory.WORKS: FULL,
    ExpenseCategory.CONDO_FEES: FULL,
    ExpenseCategory.PROPERTY_TAX: FULL,
    ExpenseCategory.INSURANCE: FULL,
    ExpenseCategory.LOAN_INTEREST: FULL,
    ExpenseCategory.MANAGEMENT: FULL,
    ExpenseCategory.UTILITIES: 0,
    ExpenseCategory.OTHER: 0,
}

# Rates offered in the form (free values are accepted too).
SUGGESTED = (100, 50, 0)


def is_furnished(property_) -> bool:
    return bool(getattr(property_, "is_furnished", False))


def auto_rate(expense, furnished: bool) -> int:
    if furnished:
        return FULL
    if expense.recoverable:
        return 0
    return UNFURNISHED.get(expense.category, 0)


def rate(expense, furnished: bool) -> int:
    """The rate typed for the expense, or the automatic one."""
    return expense.deductible_bp if expense.deductible_bp is not None else auto_rate(expense, furnished)


def amount(expense, furnished: bool) -> int:
    return expense.amount_cents * rate(expense, furnished) // FULL


def parse_rate(raw) -> int | None:
    """« 100 », « 50 % », « 33,3 » → basis points; empty or « auto » → None (automatic)."""
    text = "".join(str(raw or "").split()).rstrip("%").replace(",", ".").lower()
    if text in ("", "auto", "automatique"):
        return None
    try:
        value = Decimal(text)
        if not value.is_finite() or not 0 <= value <= 100:
            raise ValueError
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Le taux déductible est un pourcentage entre 0 et 100 (vide = automatique).") from exc
    return int((value * 100).quantize(Decimal("1")))


def text(bp: int | None) -> str:
    """750 → « 7,5 % »; None → ""."""
    if bp is None:
        return ""
    return percent_text(bp)


def percent_text(bp: int) -> str:
    """Basis points as a French percentage: 10 000 → « 100 % », 750 → « 7,5 % »."""
    value = f"{Decimal(bp) / 100:.2f}".rstrip("0").rstrip(".")
    return value.replace(".", ",") + " %"


def describe(expense, property_) -> dict:
    """What the expenses table shows: the rate, whether it is automatic, and why."""
    furnished = is_furnished(property_)
    automatic = expense.deductible_bp is None
    value = rate(expense, furnished)
    if not automatic:
        why = "Taux saisi pour cette dépense."
    elif furnished:
        why = "Location meublée (LMNP au réel) : les dépenses faites pour la location se déduisent."
    elif expense.recoverable:
        why = "Charge récupérable : remboursée par le locataire, elle ne se déduit pas."
    elif value:
        why = "Déductible des revenus fonciers (déclaration 2044) pour cette catégorie."
    else:
        why = "Non déduite par défaut pour cette catégorie : indiquez un taux si elle est déductible."
    return {"bp": value, "text": text(value), "automatic": automatic, "why": why}
