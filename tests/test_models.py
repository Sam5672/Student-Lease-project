from decimal import Decimal

import pytest
from pydantic import ValidationError

from lease_assistant.models import Evidence, LeaseFields, MoneyField


def test_fields_default_to_not_found():
    assert LeaseFields().monthly_rent.amount is None


def test_amount_without_evidence_is_rejected():
    with pytest.raises(ValidationError):
        MoneyField(amount=Decimal("900"))


def test_evidence_without_amount_is_rejected():
    with pytest.raises(ValidationError):
        MoneyField(evidence=Evidence(quote="Rent is $900", page=1))
