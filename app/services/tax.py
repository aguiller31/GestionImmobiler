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
from app.services import deductibility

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
    rows = [row for row in summary["rows"]
            if not _furnished(row["property"]) and (row["rent"] or not row["stays"])]
    ids = {row["property"].id for row in rows}
    by_category: dict[ExpenseCategory, int] = {}
    unclassified = 0
    other = 0  # « Autre » and utilities given a rate by the landlord
    for expense in summary["expenses"]:
        if expense.property_id not in ids:
            continue
        deductible = deductibility.amount(expense, furnished=False)
        if expense.deductible_bp is None and not expense.recoverable and \
                expense.category in (ExpenseCategory.OTHER, ExpenseCategory.UTILITIES):
            unclassified += expense.amount_cents
        elif expense.category in (ExpenseCategory.OTHER, ExpenseCategory.UTILITIES):
            other += deductible
        elif deductible:
            by_category[expense.category] = by_category.get(expense.category, 0) + deductible
    rented = [row for row in rows if row["rent"]]
    gross = sum(row["rent"] for row in rows)
    lines = [{"code": "211", "label": "Loyers bruts encaissés", "cents": gross}]
    deductions = [{"code": code, "label": label, "cents": by_category.get(category, 0)}
                  for code, label, category in LINES_2044]
    units = f"{len(rented)} local" if len(rented) < 2 else f"{len(rented)} locaux"
    deductions.insert(1, {"code": "222", "label": f"Autres frais de gestion (forfait de 20 € × {units})",
                          "cents": MANAGEMENT_FLAT_FEE * len(rented)})
    if other:
        deductions.append({"code": "", "label": "Autres dépenses déclarées déductibles (à reporter sur la ligne adaptée)",
                           "cents": other})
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


# ---------------------------------------------------------------- furnished (LMNP)

MICRO_BIC_LIMIT = 7_770_000
MICRO_BIC_ALLOWANCE_BP = 5000
# Unclassified furnished tourist rentals (short stays), since the 2025 incomes.
MICRO_BIC_TOURISM_LIMIT = 1_500_000
MICRO_BIC_TOURISM_ALLOWANCE_BP = 3000
LAND_SHARE_BP = 1500  # part of the price that is land, not depreciated
BUILDING_YEARS = 30


def depreciation(property_, year: int) -> int:
    """Straight-line depreciation of the building for the year (prorated the first year)."""
    from datetime import date

    from app.services.properties import acquisition_cost

    price, bought = acquisition_cost(property_), property_.purchase_date
    if not price or bought is None or bought.year > year:
        return 0
    base = price - price * LAND_SHARE_BP // 10_000
    yearly = base // BUILDING_YEARS
    if year >= bought.year + BUILDING_YEARS:
        return 0
    if year == bought.year:
        days = (date(year, 12, 31) - bought).days + 1
        return yearly * days // 365
    return yearly


def furnished(summary: dict) -> dict:
    """LMNP figures (BIC, form 2031 for the réel regime) for the furnished properties."""
    year = summary["year"]
    rows = [row for row in summary["rows"] if _furnished(row["property"]) or row["stays"]]
    ids = {row["property"].id for row in rows}
    long_term = sum(row["rent"] + row["charges"] for row in rows if _furnished(row["property"]))
    stays_gross = sum(row["stays"] + row.get("stays_fees", 0) for row in rows)
    receipts = long_term + stays_gross
    expenses = sum(deductibility.amount(e, furnished=True) for e in summary["expenses"] if e.property_id in ids)
    expenses += sum(row.get("stays_fees", 0) for row in rows)
    before = receipts - expenses
    available = sum(depreciation(row["property"], year) for row in rows)
    used = max(0, min(available, before))  # depreciation may not create a deficit
    micro_taxable = (long_term - long_term * MICRO_BIC_ALLOWANCE_BP // 10_000
                     + stays_gross - stays_gross * MICRO_BIC_TOURISM_ALLOWANCE_BP // 10_000)
    micro_allowed = long_term + stays_gross <= MICRO_BIC_LIMIT and stays_gross <= MICRO_BIC_TOURISM_LIMIT
    reel = before - used
    return {
        "properties": [row["property"] for row in rows],
        "long_term": long_term,
        "stays": stays_gross,
        "receipts": receipts,
        "expenses": expenses,
        "before_depreciation": before,
        "depreciation_available": available,
        "depreciation_used": used,
        "depreciation_carried": available - used,
        "missing_price": [row["property"].name for row in rows
                          if not (row["property"].purchase_price_cents and row["property"].purchase_date)],
        "reel": reel,
        "micro_allowed": micro_allowed,
        "micro_taxable": micro_taxable,
        "best": "micro" if micro_allowed and micro_taxable <= max(reel, 0) else "reel",
    }
