"""Help with the yearly tax return of rental income (France), from the year's finances.

Unfurnished rentals (revenus fonciers, form 2044): gross rents excluding recoverable charges,
then the deductible expenses by line. Recoverable expenses are left out on both sides (the
charges collected are not income). Micro-foncier: 30 % flat allowance when the household's gross
unfurnished rents are at most 15 000 €; otherwise, or by choice for 3 years, the réel regime.
A deficit (other than loan interest) reduces the global income up to 10 700 € a year.

It prepares the figures; it does not replace the official forms or an accountant.
"""

from __future__ import annotations

from app.models import ExpenseCategory

MICRO_FONCIER_LIMIT = 1_500_000
MICRO_FONCIER_ALLOWANCE_BP = 3000
MANAGEMENT_FLAT_FEE = 2000  # line 222: 20 € per rented unit
GLOBAL_DEFICIT_LIMIT = 1_070_000

LINES_2044 = [
    ("221", "Frais d’administration et de gestion", ExpenseCategory.MANAGEMENT),
    ("223", "Primes d’assurance", ExpenseCategory.INSURANCE),
    ("224", "Dépenses de réparation, d’entretien et d’amélioration", ExpenseCategory.WORKS),
    ("227", "Taxes foncières (hors taxe d’ordures ménagères)", ExpenseCategory.PROPERTY_TAX),
    ("229", "Provisions pour charges de copropriété", ExpenseCategory.CONDO_FEES),
    ("250", "Intérêts d’emprunt", ExpenseCategory.LOAN_INTEREST),
]


def _furnished(property_) -> bool:
    return bool(property_.is_furnished)


def unfurnished(summary: dict) -> dict:
    """Form 2044 figures for the unfurnished properties of a yearly summary."""
    rows = [row for row in summary["rows"] if not _furnished(row["property"])]
    ids = {row["property"].id for row in rows}
    by_category: dict[ExpenseCategory, int] = {}
    unclassified = 0
    for expense in summary["expenses"]:
        if expense.property_id not in ids or expense.recoverable:
            continue
        if expense.category == ExpenseCategory.OTHER:
            unclassified += expense.amount_cents
        else:
            by_category[expense.category] = by_category.get(expense.category, 0) + expense.amount_cents
    rented = [row for row in rows if row["rent"]]
    gross = sum(row["rent"] for row in rows)
    lines = [{"code": "211", "label": "Loyers bruts encaissés", "cents": gross}]
    deductions = [{"code": code, "label": label, "cents": by_category.get(category, 0)}
                  for code, label, category in LINES_2044]
    units = f"{len(rented)} local" if len(rented) < 2 else f"{len(rented)} locaux"
    deductions.insert(1, {"code": "222", "label": f"Autres frais de gestion (forfait de 20 € × {units})",
                          "cents": MANAGEMENT_FLAT_FEE * len(rented)})
    total_deductions = sum(line["cents"] for line in deductions)
    interest = by_category.get(ExpenseCategory.LOAN_INTEREST, 0)
    net = gross - total_deductions
    micro_taxable = gross - gross * MICRO_FONCIER_ALLOWANCE_BP // 10_000
    deficit = max(0, -net)
    # The part of the deficit coming from loan interest only offsets future rental income.
    deficit_global = min(GLOBAL_DEFICIT_LIMIT, max(0, deficit - interest)) if deficit else 0
    return {
        "properties": [row["property"] for row in rows],
        "gross": gross,
        "lines": lines,
        "deductions": deductions,
        "total_deductions": total_deductions,
        "unclassified": unclassified,
        "net": net,
        "micro_allowed": gross <= MICRO_FONCIER_LIMIT,
        "micro_taxable": micro_taxable,
        "best": "micro" if gross <= MICRO_FONCIER_LIMIT and micro_taxable <= max(net, 0) else "reel",
        "deficit": deficit,
        "deficit_global": deficit_global,
        "deficit_carried": deficit - deficit_global,
    }
