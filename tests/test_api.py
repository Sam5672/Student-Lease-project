"""Whole-lease tests: a real PDF goes in, with only the model's reply faked."""

from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openai import OpenAIError
from reportlab.pdfgen import canvas

from lease_assistant import extract
from lease_assistant.api import app
from lease_assistant.pdf_text import MAX_BYTES

PAGES = [
    [
        "INVENTED TEST LEASE between Example Rentals and Pat Placeholder.",
        "The term begins August 1, 2027 and ends July 31, 2028.",
        "Rent for the whole apartment is $2,400.00 per month.",
    ],
    [
        "A security deposit of $1,200 is due at signing for the apartment.",
        "Each tenant pays a $120 move-in fee once and $25 per month for trash service.",
        "Tenant pays for electricity. This page has filler so it reads like a typed lease.",
    ],
]


def make_pdf(pages=PAGES):
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    for lines in pages:
        for i, line in enumerate(lines):
            pdf.drawString(50, 780 - 20 * i, line)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def found(value, quote, page):
    return {"value": value, "quote": quote, "page": page}


def fee(name, amount, frequency, quote, page=2):
    return {
        "name": name,
        "amount": amount,
        "frequency": frequency,
        "basis": "per_person",
        "mandatory": True,
        "quote": quote,
        "page": page,
    }


FEE_LINE = PAGES[1][1]


def reply(**changes):
    term = PAGES[0][1]
    data = {
        "monthly_rent": found("$2,400.00", PAGES[0][2], 1),
        "rent_basis": "per_unit",
        "security_deposit": found("$1,200", "A security deposit of $1,200", 2),
        "deposit_basis": "per_unit",
        "start_date": found("2027-08-01", term, 1),
        "end_date": found("2028-07-31", term, 1),
        "fees": [
            fee("Move-in fee", "$120", "one_time", FEE_LINE),
            fee("Trash", "$25", "monthly", FEE_LINE),
        ],
        "utilities": [
            {
                "name": "Electricity",
                "paid_by": "tenant",
                "quote": "Tenant pays for electricity.",
                "page": 2,
            }
        ],
    }
    return extract._Reply.model_validate(data | changes)


@pytest.fixture
def check(monkeypatch):
    """Upload a PDF while the model returns the given reply or raises the given error."""
    monkeypatch.setenv("LEASE_MODEL", "test-model")

    def run(answer, pdf=None, tenants=2):
        def parse(**kwargs):
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(output_parsed=answer)

        fake = SimpleNamespace(responses=SimpleNamespace(parse=parse))
        monkeypatch.setattr(extract, "OpenAI", lambda: fake)
        files = {"file": ("lease.pdf", make_pdf() if pdf is None else pdf, "application/pdf")}
        return TestClient(app).post("/leases/check", files=files, data={"tenants": tenants})

    return run


def test_lease_becomes_a_verified_cost(check):
    body = check(reply()).json()
    # $2,400 / 2 people = $1,200, plus $120 over 12 months = $10, plus $25.
    assert Decimal(body["cost"]["monthly_total"]) == Decimal("1235.00")
    assert Decimal(body["cost"]["deposit"]) == Decimal("600.00")
    assert body["cost"]["complete"] is True
    assert body["cost"]["utilities_not_included"] == ["Electricity"]
    assert body["lease"]["rejected"] == []
    assert body["lease"]["fields"]["monthly_rent"]["evidence"]["page"] == 1
    assert "not legal advice" in body["notice"]


def test_invented_rent_never_reaches_the_student(check):
    invented = found("$900", "Rent is $900 per month.", 1)
    body = check(reply(monthly_rent=invented)).json()
    assert body["lease"]["fields"]["monthly_rent"]["amount"] is None
    assert body["cost"]["monthly_total"] is None


@pytest.mark.parametrize(
    "bad_fee",
    [
        fee("Admin fee", "$75", "monthly", "An admin fee of $75 applies."),  # invented quote
        fee("Admin fee", "5%", "monthly", FEE_LINE),  # amount that cannot be parsed
    ],
)
def test_dropped_required_fee_makes_the_cost_incomplete(check, bad_fee):
    cost = check(reply(fees=[bad_fee])).json()["cost"]
    assert Decimal(cost["monthly_total"]) == Decimal("1200.00")
    assert cost["complete"] is False
    assert "fees_dropped" in [issue["code"] for issue in cost["issues"]]


def test_dropped_optional_fee_does_not_make_the_cost_incomplete(check):
    late = fee("Late fee", "5%", "unknown", FEE_LINE) | {"mandatory": False}
    assert check(reply(fees=[late])).json()["cost"]["complete"] is True


def test_file_that_is_not_a_pdf(check):
    response = check(reply(), pdf=b"hello")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "not_a_pdf"


def test_model_failure_is_reported_without_details(check):
    response = check(OpenAIError("secret detail"))
    assert response.status_code == 502
    assert "secret" not in response.text


def test_tenants_must_be_positive(check):
    assert check(reply(), tenants=0).status_code == 422


def test_misquoted_optional_fee_does_not_make_the_cost_incomplete(check):
    late = fee("Late fee", "$75", "unknown", "A late fee of $75 applies.") | {"mandatory": False}
    assert check(reply(fees=[late])).json()["cost"]["complete"] is True


def test_exact_repeat_of_a_fee_is_charged_once(check):
    trash = fee("Trash", "$25", "monthly", FEE_LINE)
    cost = check(reply(fees=[trash, trash])).json()["cost"]
    assert Decimal(cost["monthly_total"]) == Decimal("1225.00")


def test_matching_fees_are_flagged_as_a_possible_duplicate(check):
    trash = fee("Trash", "$25", "monthly", FEE_LINE)
    cost = check(reply(fees=[trash, trash | {"name": "Trash service"}])).json()["cost"]
    assert Decimal(cost["monthly_total"]) == Decimal("1250.00")
    assert [issue["code"] for issue in cost["issues"]] == ["possible_duplicate"]


@pytest.mark.parametrize("quote", [None, "Tenant pays for gas."])
def test_dropped_utility_is_reported(check, quote):
    gas = {"name": "Gas", "paid_by": "tenant", "quote": quote, "page": 2}
    cost = check(reply(utilities=[gas])).json()["cost"]
    assert [issue["code"] for issue in cost["issues"]] == ["utilities_dropped"]


def test_absurd_amount_is_not_found_instead_of_a_crash(check):
    response = check(reply(monthly_rent=found("9" * 30, PAGES[0][2], 1)))
    assert response.status_code == 200
    assert response.json()["cost"]["monthly_total"] is None


def test_invalid_request_does_not_repeat_what_was_sent():
    response = TestClient(app).post("/leases/check", data={"file": "Zeb Testperson owes $900"})
    assert response.status_code == 422
    assert response.json()["detail"]["fields"] == ["file"]
    assert "Zeb" not in response.text


def test_oversized_upload_is_rejected(check):
    response = check(reply(), pdf=b"%PDF-" + b"0" * MAX_BYTES)
    assert response.json()["detail"]["code"] == "too_large"
