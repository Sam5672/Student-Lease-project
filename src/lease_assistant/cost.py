"""One person's monthly cost, calculated in code from verified lease fields.

An amount that cannot be calculated correctly is left out and reported as an
issue. It is never guessed.
"""

from calendar import monthrange
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from lease_assistant.models import Basis, Evidence, Fee, LeaseFields, Model

ISSUE_MESSAGES = {
    "rent_not_found": "No monthly rent was found, so there is no monthly total.",
    "unknown_basis": "The lease does not say if this is per person or for the whole unit.",
    "unknown_frequency": "The lease does not say how often this is charged.",
    "invalid_dates": "The end date is before the start date, or a date is unusable.",
    "no_valid_term": "This one-time fee cannot be spread without valid start and end dates.",
    "term_under_one_month": "This one-time fee is not spread because the term is under a month.",
    "fees_dropped": "At least one required fee was left out because we could not confirm it.",
    "possible_duplicate": "This matches another fee. If it is the same one, the total is too high.",
    "utilities_dropped": "At least one utility was left out because we could not confirm it.",
    "unknown_utility_payer": "The lease does not say who pays for this utility.",
}


class Issue(Model):
    item: str  # what the issue is about, such as a fee name
    code: str  # a key of ISSUE_MESSAGES
    message: str


class LineItem(Model):
    """One part of the monthly total, with what is needed to explain it."""

    name: str
    lease_amount: Decimal  # as written in the lease, before any division
    frequency: Literal["monthly", "one_time"]
    basis: Basis
    monthly_share: Decimal  # one person's monthly cost, in cents
    evidence: Evidence


class CostEstimate(Model):
    tenants: int
    term_months: Decimal | None  # rounded for display; the math uses the exact value
    monthly_items: list[LineItem]
    monthly_total: Decimal | None  # the sum of monthly_items; None without usable rent
    complete: bool  # False if a mandatory cost was left out: show "at least"
    deposit: Decimal | None  # one person's share, never part of monthly_total
    optional_fees: list[Fee]  # as written in the lease, never part of monthly_total
    utilities_not_included: list[str]  # paid by the tenant, amount not in the lease
    issues: list[Issue]


def to_cents(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def add_months(start: date, months: int) -> date:
    """Same day in a later month, or the 1st of the month after if that day does not exist."""
    years, month_index = divmod(start.month - 1 + months, 12)
    year, month = start.year + years, month_index + 1
    if start.day > monthrange(year, month)[1]:
        return date(year, month + 1, 1)  # never December, which has 31 days
    return date(year, month, start.day)


def term_in_months(start: date, end: date) -> Decimal:
    """Whole months, plus leftover days as a share of the next month. Both dates count."""
    day_after = end + timedelta(days=1)
    whole = 0
    while add_months(start, whole + 1) <= day_after:
        whole += 1
    month_start, next_month = add_months(start, whole), add_months(start, whole + 1)
    return whole + Decimal((day_after - month_start).days) / (next_month - month_start).days


def one_share(amount: Decimal, basis: Basis, tenants: int) -> Decimal | None:
    """One person's share, or None if the lease does not say how it is split."""
    if tenants == 1 or basis == "per_person":
        return amount
    return amount / tenants if basis == "per_unit" else None


def fee_problem(fee: Fee, tenants: int, term: Decimal | None) -> str | None:
    """The first reason this fee cannot be part of the monthly cost, if any."""
    if one_share(fee.amount, fee.basis, tenants) is None:
        return "unknown_basis"
    if fee.frequency == "unknown":
        return "unknown_frequency"
    if fee.frequency == "one_time" and term is None:
        return "no_valid_term"
    if fee.frequency == "one_time" and term < 1:
        return "term_under_one_month"
    return None


def estimate_cost(fields: LeaseFields, tenants: int = 1) -> CostEstimate:
    """Estimate what one of `tenants` people pays each month."""
    if tenants < 1:
        raise ValueError("tenants must be at least 1")

    issues: list[Issue] = []
    items: list[LineItem] = []

    def report(item: str, code: str) -> None:
        issues.append(Issue(item=item, code=code, message=ISSUE_MESSAGES[code]))

    term = None
    start, end = fields.start_date.value, fields.end_date.value
    if start and end:
        if start <= end and end.year < date.max.year:  # Python has no dates after year 9999
            term = term_in_months(start, end)
        else:
            report("Lease term", "invalid_dates")

    rent = fields.monthly_rent
    rent_share = None
    if rent.amount is None:
        report("Rent", "rent_not_found")
    else:
        rent_share = one_share(rent.amount, fields.rent_basis, tenants)
        if rent_share is None:
            report("Rent", "unknown_basis")
        else:
            items.append(
                LineItem(
                    name="Rent",
                    lease_amount=rent.amount,
                    frequency="monthly",
                    basis=fields.rent_basis,
                    monthly_share=to_cents(rent_share),
                    evidence=rent.evidence,
                )
            )

    mandatory_fees: list[Fee] = []
    for fee in fields.fees:
        if fee.mandatory and fee not in mandatory_fees:  # an exact repeat is one fee
            mandatory_fees.append(fee)

    charges = set()
    for fee in mandatory_fees:
        # Leases often state a fee in a summary and again in a clause. Two real fees can
        # also match, so count both and tell the student.
        charge = (fee.amount, fee.frequency, fee.basis)
        if charge in charges:
            report(fee.name, "possible_duplicate")
        charges.add(charge)

        problem = fee_problem(fee, tenants, term)
        if problem:
            report(fee.name, problem)
            continue
        share = one_share(fee.amount, fee.basis, tenants)
        if fee.frequency == "one_time":
            share /= term
        items.append(
            LineItem(
                name=fee.name,
                lease_amount=fee.amount,
                frequency=fee.frequency,
                basis=fee.basis,
                monthly_share=to_cents(share),
                evidence=fee.evidence,
            )
        )

    if fields.dropped_mandatory_fees:
        report("Fees", "fees_dropped")

    deposit = None
    if fields.security_deposit.amount is not None:
        deposit = one_share(fields.security_deposit.amount, fields.deposit_basis, tenants)
        if deposit is None:
            report("Security deposit", "unknown_basis")

    for utility in fields.utilities:
        if utility.paid_by == "unknown":
            report(utility.name, "unknown_utility_payer")

    if fields.dropped_utilities:
        report("Utilities", "utilities_dropped")

    return CostEstimate(
        tenants=tenants,
        term_months=None if term is None else to_cents(term),
        monthly_items=items,
        # Adding the rounded items means the total always matches what is displayed.
        monthly_total=None if rent_share is None else sum(item.monthly_share for item in items),
        # Rent and every mandatory fee are included, and none was dropped earlier.
        complete=len(items) == 1 + len(mandatory_fees) and not fields.dropped_mandatory_fees,
        deposit=None if deposit is None else to_cents(deposit),
        optional_fees=[fee for fee in fields.fees if not fee.mandatory],
        utilities_not_included=[u.name for u in fields.utilities if u.paid_by == "tenant"],
        issues=issues,
    )
