"""Expected values are worked out by hand. The comments show the arithmetic."""

from datetime import date
from decimal import Decimal

import pytest

from lease_assistant.cost import CostEstimate, estimate_cost, term_in_months
from lease_assistant.models import (
    DateField,
    Evidence,
    Fee,
    LeaseFields,
    MoneyField,
    Utility,
)

EVIDENCE = Evidence(quote="Invented text from Pretend Pines Apartments", page=1)
YEAR = (date(2027, 8, 1), date(2028, 7, 31))  # exactly 12 months


def make_lease(
    rent: str | None = "1200",
    rent_basis: str = "per_person",
    term: tuple[date, date] | None = YEAR,
    **other,
) -> LeaseFields:
    if rent is not None:
        other["monthly_rent"] = MoneyField(amount=Decimal(rent), evidence=EVIDENCE)
    if term is not None:
        other["start_date"] = DateField(value=term[0], evidence=EVIDENCE)
        other["end_date"] = DateField(value=term[1], evidence=EVIDENCE)
    return LeaseFields(rent_basis=rent_basis, **other)


def make_fee(
    amount: str,
    frequency: str = "monthly",
    basis: str = "per_person",
    mandatory: bool = True,
    name: str = "Moonbeam fee",
) -> Fee:
    return Fee(
        name=name,
        amount=Decimal(amount),
        frequency=frequency,
        basis=basis,
        mandatory=mandatory,
        evidence=EVIDENCE,
    )


def deposit(amount: str) -> MoneyField:
    return MoneyField(amount=Decimal(amount), evidence=EVIDENCE)


def shares(estimate: CostEstimate) -> list[tuple[str, Decimal]]:
    return [(item.name, item.monthly_share) for item in estimate.monthly_items]


def issues(estimate: CostEstimate) -> list[tuple[str, str]]:
    return [(issue.item, issue.code) for issue in estimate.issues]


# Term length


@pytest.mark.parametrize(
    ("start", "end", "months"),
    [
        (date(2027, 8, 1), date(2028, 7, 31), Decimal(12)),
        (date(2027, 8, 15), date(2028, 8, 14), Decimal(12)),
        (date(2027, 8, 1), date(2027, 8, 31), Decimal(1)),
        # Aug 15 to Jun 14 is 10 months. Jun 15 to 29 is 15 of the 30 days to Jul 14.
        (date(2027, 8, 15), date(2028, 6, 29), Decimal("10.5")),
        # One day out of a 31-day month.
        (date(2027, 8, 1), date(2027, 8, 1), Decimal(1) / 31),
        # 14 days of February: 28 days in 2027, 29 days in 2028.
        (date(2027, 2, 1), date(2027, 2, 14), Decimal("0.5")),
        (date(2028, 2, 1), date(2028, 2, 14), Decimal(14) / 29),
        (date(2028, 2, 1), date(2028, 2, 29), Decimal(1)),
        (date(2028, 2, 29), date(2029, 2, 28), Decimal(12)),
        # The 31st: a month with no 31st ends on its last day.
        (date(2027, 8, 31), date(2028, 8, 30), Decimal(12)),
        (date(2027, 8, 31), date(2027, 9, 30), Decimal(1)),
        (date(2027, 1, 31), date(2027, 2, 28), Decimal(1)),
        (date(2028, 1, 31), date(2028, 2, 29), Decimal(1)),
        (date(2027, 1, 31), date(2027, 3, 30), Decimal(2)),
        # Jan 31 to Feb 28 is 1 month. Mar 1 to 15 is 15 of the 30 days to Mar 30.
        (date(2027, 1, 31), date(2027, 3, 15), Decimal("1.5")),
    ],
)
def test_term_in_months(start: date, end: date, months: Decimal):
    assert term_in_months(start, end) == months


# Normal leases


def test_twelve_month_lease_shared_by_two():
    lease = make_lease(
        rent="2400",
        rent_basis="per_unit",
        security_deposit=deposit("1000"),
        deposit_basis="per_unit",
        fees=[
            make_fee("50", basis="per_unit", name="Trash fee"),
            make_fee("240", frequency="one_time", name="Move-in fee"),
            make_fee("75", mandatory=False, name="Late fee"),
        ],
        utilities=[
            Utility(name="Electricity", paid_by="tenant", evidence=EVIDENCE),
            Utility(name="Water", paid_by="landlord", evidence=EVIDENCE),
        ],
    )
    estimate = estimate_cost(lease, tenants=2)
    assert estimate.term_months == Decimal("12.00")
    assert shares(estimate) == [
        ("Rent", Decimal("1200.00")),  # 2400 / 2
        ("Trash fee", Decimal("25.00")),  # 50 / 2
        ("Move-in fee", Decimal("20.00")),  # 240 / 12, already per person
    ]
    assert estimate.monthly_total == Decimal("1245.00")
    assert estimate.deposit == Decimal("500.00")  # 1000 / 2
    assert [fee.name for fee in estimate.optional_fees] == ["Late fee"]
    assert estimate.utilities_not_included == ["Electricity"]
    assert estimate.issues == []
    assert estimate.complete


def test_line_item_keeps_what_is_needed_to_explain_it():
    lease = make_lease(fees=[make_fee("240", frequency="one_time", basis="per_unit")])
    item = estimate_cost(lease, tenants=2).monthly_items[1]
    assert item.lease_amount == Decimal("240")
    assert item.frequency == "one_time"
    assert item.basis == "per_unit"
    assert item.monthly_share == Decimal("10.00")  # 240 / 2 / 12
    assert item.evidence == EVIDENCE


def test_per_person_rent_is_not_divided():
    assert estimate_cost(make_lease(rent="900"), tenants=3).monthly_total == Decimal("900.00")


def test_ten_and_a_half_month_lease_spreads_one_time_fee():
    lease = make_lease(
        term=(date(2027, 8, 15), date(2028, 6, 29)),
        fees=[make_fee("210", frequency="one_time")],
    )
    estimate = estimate_cost(lease)
    assert estimate.term_months == Decimal("10.50")
    assert estimate.monthly_total == Decimal("1220.00")  # 1200 + 210 / 10.5


def test_one_month_lease_takes_the_whole_one_time_fee():
    lease = make_lease(
        term=(date(2027, 6, 1), date(2027, 6, 30)), fees=[make_fee("100", frequency="one_time")]
    )
    assert estimate_cost(lease).monthly_total == Decimal("1300.00")


def test_displayed_items_add_up_to_the_total():
    lease = make_lease(
        rent="1000",
        rent_basis="per_unit",
        fees=[
            make_fee("100", basis="per_unit"),
            make_fee("100", basis="per_unit").model_copy(update={"name": "Another fee"}),
        ],
    )
    estimate = estimate_cost(lease, tenants=3)
    # 333.333..., 33.333... and 33.333... are displayed as 333.33, 33.33 and 33.33.
    assert [share for _, share in shares(estimate)] == [
        Decimal("333.33"),
        Decimal("33.33"),
        Decimal("33.33"),
    ]
    assert estimate.monthly_total == Decimal("399.99")


def test_half_a_cent_rounds_up():
    lease = make_lease(rent="1000.25", rent_basis="per_unit")
    assert estimate_cost(lease, tenants=2).monthly_total == Decimal("500.13")  # 500.125


def test_term_is_not_rounded_before_dividing():
    # 14 days of Feb 2028 after one month: 1 + 14/29 = 43/29 months.
    lease = make_lease(
        term=(date(2028, 1, 1), date(2028, 2, 14)), fees=[make_fee("4300", frequency="one_time")]
    )
    # 4300 / (43/29) = 2900. Using the displayed 1.48 would give 2905.41.
    assert estimate_cost(lease).monthly_total == Decimal("4100.00")


# Issues


def test_missing_rent_means_no_total():
    estimate = estimate_cost(make_lease(rent=None, fees=[make_fee("50")]))
    assert estimate.monthly_total is None
    assert shares(estimate) == [("Moonbeam fee", Decimal("50.00"))]
    assert issues(estimate) == [("Rent", "rent_not_found")]
    assert not estimate.complete


def test_unknown_rent_basis_with_two_tenants_means_no_total():
    estimate = estimate_cost(make_lease(rent_basis="unknown", fees=[make_fee("50")]), tenants=2)
    assert estimate.monthly_total is None
    assert issues(estimate) == [("Rent", "unknown_basis")]
    assert not estimate.complete


def test_unknown_basis_is_fine_for_one_tenant():
    lease = make_lease(
        rent_basis="unknown",
        security_deposit=deposit("600"),
        fees=[make_fee("50", basis="unknown")],
    )
    estimate = estimate_cost(lease)
    assert estimate.monthly_total == Decimal("1250.00")
    assert estimate.deposit == Decimal("600.00")
    assert estimate.issues == []
    assert estimate.complete


@pytest.mark.parametrize(
    ("fee", "tenants", "term", "expected"),
    [
        (make_fee("50", basis="unknown"), 2, YEAR, [("Moonbeam fee", "unknown_basis")]),
        (make_fee("50", frequency="unknown"), 1, YEAR, [("Moonbeam fee", "unknown_frequency")]),
        (make_fee("50", frequency="one_time"), 1, None, [("Moonbeam fee", "no_valid_term")]),
        (
            make_fee("50", frequency="one_time"),
            1,
            (date(2027, 6, 1), date(2027, 6, 29)),
            [("Moonbeam fee", "term_under_one_month")],
        ),
        (
            make_fee("50", frequency="one_time"),
            1,
            (date(2027, 6, 2), date(2027, 6, 1)),
            [("Lease term", "invalid_dates"), ("Moonbeam fee", "no_valid_term")],
        ),
    ],
)
def test_mandatory_fee_that_cannot_be_included(fee, tenants, term, expected):
    estimate = estimate_cost(make_lease(term=term, fees=[fee]), tenants=tenants)
    assert shares(estimate) == [("Rent", Decimal("1200.00"))]
    assert estimate.monthly_total == Decimal("1200.00")
    assert issues(estimate) == expected
    assert all(issue.message for issue in estimate.issues)
    assert not estimate.complete


@pytest.mark.parametrize(
    "term",
    [(date(2028, 7, 31), date(2027, 8, 1)), (date(2027, 8, 1), date(9999, 12, 31))],
)
def test_invalid_dates_do_not_crash_or_hide_the_rent(term):
    estimate = estimate_cost(make_lease(term=term))
    assert estimate.term_months is None
    assert estimate.monthly_total == Decimal("1200.00")
    assert issues(estimate) == [("Lease term", "invalid_dates")]
    assert estimate.complete  # no mandatory cost was left out


def test_optional_fee_with_unknown_details_is_only_listed():
    fee = make_fee("75", frequency="unknown", basis="unknown", mandatory=False)
    estimate = estimate_cost(make_lease(fees=[fee]), tenants=2)
    assert estimate.monthly_total == Decimal("1200.00")
    assert estimate.optional_fees == [fee]
    assert estimate.issues == []
    assert estimate.complete


def test_unknown_deposit_basis_does_not_change_the_monthly_cost():
    estimate = estimate_cost(make_lease(security_deposit=deposit("600")), tenants=2)
    assert estimate.deposit is None
    assert issues(estimate) == [("Security deposit", "unknown_basis")]
    assert estimate.monthly_total == Decimal("1200.00")
    assert estimate.complete


def test_unknown_utility_payer_is_reported():
    lease = make_lease(utilities=[Utility(name="Gas", paid_by="unknown", evidence=EVIDENCE)])
    estimate = estimate_cost(lease)
    assert estimate.utilities_not_included == []
    assert issues(estimate) == [("Gas", "unknown_utility_payer")]


@pytest.mark.parametrize("tenants", [0, -1])
def test_tenants_must_be_at_least_one(tenants: int):
    with pytest.raises(ValueError, match="at least 1"):
        estimate_cost(make_lease(), tenants=tenants)
