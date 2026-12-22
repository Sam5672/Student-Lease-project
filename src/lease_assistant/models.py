"""Data shared by every step of the lease checker.

Every extracted value carries evidence: the exact lease text and its page.
A value without evidence is invalid, and a missing value is "not found".
"""

from datetime import date
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Basis = Literal["per_person", "per_unit", "unknown"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PageText(Model):
    page: int = Field(ge=1, description="1-based page number in the PDF")
    text: str


class Evidence(Model):
    quote: str = Field(min_length=1, description="Exact text from the lease")
    page: int = Field(ge=1)


class MoneyField(Model):
    """An amount, or not found when both fields are None."""

    amount: Decimal | None = Field(default=None, ge=0)
    evidence: Evidence | None = None

    @model_validator(mode="after")
    def value_needs_evidence(self) -> Self:
        if (self.amount is None) != (self.evidence is None):
            raise ValueError("amount and evidence must be given together")
        return self


class DateField(Model):
    """A date, or not found when both fields are None."""

    value: date | None = None
    evidence: Evidence | None = None

    @model_validator(mode="after")
    def value_needs_evidence(self) -> Self:
        if (self.value is None) != (self.evidence is None):
            raise ValueError("value and evidence must be given together")
        return self


class Fee(Model):
    """A charge other than base rent and the security deposit."""

    name: str = Field(min_length=1)
    amount: Decimal = Field(ge=0)
    frequency: Literal["monthly", "one_time", "unknown"]
    basis: Basis
    mandatory: bool = Field(description="False for optional or conditional charges, like late fees")
    evidence: Evidence


class Utility(Model):
    name: str = Field(min_length=1)
    paid_by: Literal["tenant", "landlord", "unknown"]
    evidence: Evidence


class LeaseFields(Model):
    monthly_rent: MoneyField = MoneyField()
    rent_basis: Basis = "unknown"
    security_deposit: MoneyField = MoneyField()
    deposit_basis: Basis = "unknown"
    start_date: DateField = DateField()
    end_date: DateField = DateField()
    fees: list[Fee] = []
    # Mandatory fees left out because their amount or quote could not be confirmed.
    dropped_mandatory_fees: int = Field(default=0, ge=0)
    dropped_utilities: int = Field(default=0, ge=0)
    utilities: list[Utility] = []
