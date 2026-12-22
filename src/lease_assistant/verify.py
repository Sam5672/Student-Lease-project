"""Check that every extracted value is backed by the lease text.

The model can misquote or invent. Code decides what to keep: the quote must be
on its cited page, and the amount or date must be written in that quote.
Matching is exact after cleaning up characters that PDF extraction changes.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from lease_assistant.models import DateField, Evidence, LeaseFields, Model, MoneyField, PageText

Reason = Literal["quote_not_on_page", "amount_not_in_quote", "date_not_in_quote"]


class Rejection(Model):
    """Which field failed and why. Holds no lease text, so it is safe to log."""

    field: str  # a LeaseFields name, or a position such as "fees[0]"
    reason: Reason


class VerifiedLease(Model):
    fields: LeaseFields
    rejected: list[Rejection]


PDF_CHARACTERS = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "ﬀ": "ff",
        "ﬁ": "fi",
        "ﬂ": "fl",
        "ﬃ": "ffi",
        "ﬄ": "ffl",
        "\u00ad": None,  # soft hyphen
        "\u200b": None,  # zero-width space
        "\ufeff": None,  # zero-width no-break space
    }
)

# One whole number ("1,200.50", "15th") or one whole word ("tenant's", "non-refundable").
TOKEN = re.compile(r"\d+(?:[.,]\d+)*\w*|[^\W\d]\w*(?:['-]\w+)*")

# A complete number that is not a percentage. "1,20" and the "950" in "1,950" do not count.
AMOUNT = re.compile(
    r"(?<![\w.,])((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)"
    r"(?!\w|[.,][0-9]|\s?%|\spercent)"
)

DOLLARS = re.compile(r"\$ ?" + AMOUNT.pattern)

MONTHS = (
    "January February March April May June July August September October November December"
).split()


def normalize(text: str) -> str:
    """Undo PDF character changes, drop fill-in blanks and collapse whitespace."""
    text = " ".join(text.translate(PDF_CHARACTERS).replace("_", " ").split())
    return text.replace(" ,", ",")


def quote_on_page(quote: str, page: str) -> bool:
    """True if the quote is on the page and does not start or end inside a word or number."""
    quote, page = normalize(quote), normalize(page)
    if not quote:
        return False
    inside_token = {i for t in TOKEN.finditer(page) for i in range(t.start() + 1, t.end())}
    # The lookahead (?=...) also finds matches that overlap each other.
    starts = [m.start() for m in re.finditer(f"(?={re.escape(quote)})", page)]
    return any(s not in inside_token and s + len(quote) not in inside_token for s in starts)


def amount_in_quote(amount: Decimal, quote: str) -> bool:
    """True if the amount is written in the quote.

    When the quote has dollar signs, only those numbers count. Otherwise the "12" in
    "12 months, $2,400 per month" could pass as the rent.
    """
    quote = normalize(quote)
    numbers = DOLLARS.findall(quote) if "$" in quote else AMOUNT.findall(quote)
    return any(Decimal(number.replace(",", "")) == amount for number in numbers)


def date_in_quote(value: date, quote: str) -> bool:
    name = MONTHS[value.month - 1]
    month = rf"(?:{name}|{name[:4]}\.?|{name[:3]}\.?)"  # four letters covers "Sept."
    day = rf"0?{value.day}(?:st|nd|rd|th)?"
    year = f"{value.year:04}"
    forms = [
        rf"{month} {day},? {year}",  # August 15, 2027
        rf"{day}(?: day)? of {month},? {year}",  # 15th day of August, 2027
        rf"(?<!\d-)0?{value.month}([/-])0?{value.day}\1(?:{year}|{year[2:]})",  # 8/15/27
        value.isoformat(),  # 2027-08-15
    ]
    pattern = rf"(?<![\w/])(?:{'|'.join(forms)})(?![\w/])"
    return re.search(pattern, normalize(quote), re.IGNORECASE) is not None


def verify_fields(fields: LeaseFields, pages: list[PageText]) -> VerifiedLease:
    """Keep supported values, reset or remove the rest, and record each rejection."""
    rejected: list[Rejection] = []

    def accept(field: str, evidence: Evidence, value: Decimal | date | None = None) -> bool:
        reason: Reason | None = None
        if not any(
            p.page == evidence.page and quote_on_page(evidence.quote, p.text) for p in pages
        ):
            reason = "quote_not_on_page"
        elif isinstance(value, Decimal) and not amount_in_quote(value, evidence.quote):
            reason = "amount_not_in_quote"
        elif isinstance(value, date) and not date_in_quote(value, evidence.quote):
            reason = "date_not_in_quote"
        if reason:
            rejected.append(Rejection(field=field, reason=reason))
        return reason is None

    changes = {}
    for name, basis in (("monthly_rent", "rent_basis"), ("security_deposit", "deposit_basis")):
        money = getattr(fields, name)
        if money.evidence and not accept(name, money.evidence, money.amount):
            changes[name] = MoneyField()
            changes[basis] = "unknown"
    for name in ("start_date", "end_date"):
        found = getattr(fields, name)
        if found.evidence and not accept(name, found.evidence, found.value):
            changes[name] = DateField()
    kept = [accept(f"fees[{i}]", fee.evidence, fee.amount) for i, fee in enumerate(fields.fees)]
    checked = list(zip(fields.fees, kept, strict=True))
    changes["fees"] = [fee for fee, ok in checked if ok]
    changes["dropped_mandatory_fees"] = fields.dropped_mandatory_fees + sum(
        fee.mandatory and not ok for fee, ok in checked
    )
    utilities = [
        utility
        for i, utility in enumerate(fields.utilities)
        if accept(f"utilities[{i}]", utility.evidence)
    ]
    changes["utilities"] = utilities
    changes["dropped_utilities"] = fields.dropped_utilities + len(fields.utilities) - len(utilities)
    return VerifiedLease(fields=fields.model_copy(update=changes), rejected=rejected)
