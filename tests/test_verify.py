from datetime import date
from decimal import Decimal

import pytest

from lease_assistant.models import (
    DateField,
    Evidence,
    Fee,
    LeaseFields,
    MoneyField,
    PageText,
    Utility,
)
from lease_assistant.verify import (
    Rejection,
    amount_in_quote,
    date_in_quote,
    quote_on_page,
    verify_fields,
)

PAGES = [
    PageText(
        page=1,
        text="Pretend Pines Apartments\nRent is $1,200 per\nmonth for the unit.\n"
        "The term begins August 15, 2027 and ends July 31, 2028.",
    ),
    PageText(
        page=2,
        text="The deposit is $500 per tenant. An amenity fee of $40 is due monthly.\n"
        "Tenant pays electricity.",
    ),
]


def money(amount: str, quote: str, page: int) -> MoneyField:
    return MoneyField(amount=Decimal(amount), evidence=Evidence(quote=quote, page=page))


def day(value: date, quote: str, page: int) -> DateField:
    return DateField(value=value, evidence=Evidence(quote=quote, page=page))


def amenity_fee(amount: str, quote: str) -> Fee:
    return Fee(
        name="Amenity fee",
        amount=Decimal(amount),
        frequency="monthly",
        basis="per_unit",
        mandatory=True,
        evidence=Evidence(quote=quote, page=2),
    )


def electricity(quote: str) -> Utility:
    return Utility(name="Electricity", paid_by="tenant", evidence=Evidence(quote=quote, page=2))


GOOD = LeaseFields(
    monthly_rent=money("1200", "Rent is $1,200 per month", 1),
    rent_basis="per_unit",
    security_deposit=money("500", "The deposit is $500 per tenant.", 2),
    deposit_basis="per_person",
    start_date=day(date(2027, 8, 15), "begins August 15, 2027", 1),
    end_date=day(date(2028, 7, 31), "ends July 31, 2028", 1),
    fees=[amenity_fee("40", "amenity fee of $40 is due monthly")],
    utilities=[electricity("Tenant pays electricity.")],
)


def test_supported_values_are_kept_unchanged():
    result = verify_fields(GOOD, PAGES)
    assert result.fields == GOOD
    assert result.rejected == []


def test_values_that_were_not_found_are_not_rejections():
    result = verify_fields(LeaseFields(), PAGES)
    assert result.fields == LeaseFields()
    assert result.rejected == []


def test_unsupported_values_are_reset_or_removed():
    bad = LeaseFields(
        monthly_rent=money("1200", "Rent is $1,200 per month", 2),  # wrong page
        rent_basis="per_unit",
        security_deposit=money("900", "The deposit is $500 per tenant.", 2),
        deposit_basis="per_person",
        start_date=day(date(2027, 8, 16), "begins August 15, 2027", 1),
        end_date=day(date(2028, 7, 31), "ends July 31, 2028", 9),  # no such page
        fees=[
            amenity_fee("45", "amenity fee of $40 is due monthly"),
            amenity_fee("40", "amenity fee of $40 is due monthly"),
        ],
        utilities=[electricity("Landlord pays electricity.")],
    )
    result = verify_fields(bad, PAGES)
    # Everything is back to "not found" except the second fee, which was correct.
    assert result.fields == LeaseFields(
        fees=[amenity_fee("40", "amenity fee of $40 is due monthly")],
        dropped_mandatory_fees=1,
        dropped_utilities=1,
    )
    assert result.rejected == [
        Rejection(field="monthly_rent", reason="quote_not_on_page"),
        Rejection(field="security_deposit", reason="amount_not_in_quote"),
        Rejection(field="start_date", reason="date_not_in_quote"),
        Rejection(field="end_date", reason="quote_not_on_page"),
        Rejection(field="fees[0]", reason="amount_not_in_quote"),
        Rejection(field="utilities[0]", reason="quote_not_on_page"),
    ]


def test_rejecting_one_amount_keeps_the_other_basis():
    fields = GOOD.model_copy(update={"monthly_rent": money("1", "Rent is $1,200 per month", 1)})
    result = verify_fields(fields, PAGES).fields
    assert result.rent_basis == "unknown"
    assert result.deposit_basis == "per_person"


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        ("Rent is due monthly", "Rent is\n  due\tmonthly"),
        ("Rent\nis due", "Rent is\u00a0due"),
        ("the first office floor", "the ﬁrst oﬃce ﬂoor"),
        ("the ﬁrst floor", "the first floor"),
        ('the tenant\'s "Unit"', "the tenant’s “Unit”"),
        ("the tenant’s “Unit”", 'the tenant\'s "Unit"'),
        ("security deposit", "secu\u00adrity deposit"),
        ("$1,200", "Rent is $1,200."),
        ("$1,200", "Rent is $1,200, due monthly"),
        ("1,200", "Rent is $1,200"),
        ("$950", "It was $950.50 and is now $950"),  # the second match is a whole number
    ],
)
def test_quote_matches_after_pdf_cleanup(quote: str, page: str):
    assert quote_on_page(quote, page)


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        ("$1,20", "Rent is $1,200"),
        ("$1", "Rent is $1,200"),
        ("$1,", "Rent is $1,200"),
        ("200", "Rent is $1,200"),
        ("$1,200", "Rent is $1,200.50"),
        ("$95", "Rent is $950"),
        ("rent is due", "The current is due"),
        ("Rent is du", "Rent is due"),
        ("refundable deposit", "a non-refundable deposit"),
        ("the tenant", "the tenant's guest"),
        ("Rent is due", "rent is due"),  # case must match
        ("Rent is due monthly", "Rent is due each month"),
        ("Rent is $950", "Rent is $960"),
        (" ", "Rent is due"),
    ],
)
def test_quote_must_be_exact_and_whole(quote: str, page: str):
    assert not quote_on_page(quote, page)


@pytest.mark.parametrize(
    ("amount", "quote"),
    [
        ("950", "Rent is $950"),
        ("950", "Rent is $950.00."),
        ("950.5", "Rent is $950.50"),
        ("1950", "Rent is $1,950, due monthly"),
        ("1950", "Rent is 1950 dollars"),
        ("1234567.89", "worth $1,234,567.89"),
        ("0", "a fee of $0"),
    ],
)
def test_amount_is_in_quote(amount: str, quote: str):
    assert amount_in_quote(Decimal(amount), quote)


@pytest.mark.parametrize(
    ("amount", "quote"),
    [
        ("950", "Rent is $1,950"),
        ("950", "Rent is $9500"),
        ("950", "Rent is $950.50"),
        ("1", "Rent is $1,950"),
        ("50", "a fee of $.50"),
        ("120", "Rent is $1,20"),
        ("5", "a late fee of 5% of rent"),
        ("5", "a late fee of 5 percent of rent"),
        ("950", "Rent is nine hundred fifty dollars"),
    ],
)
def test_amount_is_not_in_quote(amount: str, quote: str):
    assert not amount_in_quote(Decimal(amount), quote)


@pytest.mark.parametrize(
    "quote",
    [
        "begins August 15, 2027.",
        "begins AUGUST 15 2027",
        "begins Aug. 15th, 2027",
        "begins Aug 15, 2027",
        "begins on the 15th day of August, 2027",
        "from 08/15/2027 to",
        "from 8/15/27-7/31/28",
        "begins 2027-08-15",
        "begins August\n15,  2027",
    ],
)
def test_date_is_in_quote(quote: str):
    assert date_in_quote(date(2027, 8, 15), quote)


@pytest.mark.parametrize(
    ("value", "quote"),
    [
        (date(2027, 8, 5), "begins August 15, 2027"),
        (date(2027, 8, 1), "begins August 15, 2027"),
        (date(2027, 1, 5), "begins 11/5/2027"),
        (date(2027, 1, 5), "begins 1/5/20271"),
        (date(2027, 8, 15), "begins August 15"),
        (date(2027, 8, 15), "begins August 15, 2028"),
        (date(2027, 8, 5), "begins 5/8/2027"),  # US order is month first
    ],
)
def test_date_is_not_in_quote(value: date, quote: str):
    assert not date_in_quote(value, quote)


def test_september_can_be_written_sept():
    assert date_in_quote(date(2027, 9, 1), "begins Sept. 1, 2027")


def test_bare_number_does_not_count_when_the_quote_has_dollar_amounts():
    quote = "The term is 12 months. Rent is $2,400.00 per month."
    assert not amount_in_quote(Decimal("12"), quote)
    assert amount_in_quote(Decimal("2400"), quote)
    assert amount_in_quote(Decimal("1950"), "Rent is 1950 dollars per month.")


def test_filled_in_blanks_match():
    page = "Rent is $__2,400.00__ per month from August __15__, 2027__."
    assert quote_on_page("$2,400.00", "Rent is $2,400.00 per month")
    assert quote_on_page(page, page)
    assert amount_in_quote(Decimal("2400"), page)
    assert date_in_quote(date(2027, 8, 15), page)


@pytest.mark.parametrize(
    "text", ["08-15-2027", "8-15-27", "August 15 , 2027", "the 15th of August, 2027"]
)
def test_more_common_date_forms(text):
    assert date_in_quote(date(2027, 8, 15), f"The term begins {text}.")
    assert not date_in_quote(date(2027, 8, 5), f"The term begins {text}.")


def test_wrong_end_date_is_rejected():
    pages = [PageText(page=1, text="The term ends July 31, 2028.")]
    evidence = Evidence(quote="ends July 31, 2028", page=1)
    result = verify_fields(
        LeaseFields(end_date=DateField(value=date(2028, 7, 30), evidence=evidence)), pages
    )
    assert result.fields.end_date.value is None
    assert result.rejected[0].reason == "date_not_in_quote"
