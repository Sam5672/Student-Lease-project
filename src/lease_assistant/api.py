"""HTTP entry point."""

from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from lease_assistant.cost import CostEstimate, estimate_cost
from lease_assistant.extract import ExtractionError, extract_fields
from lease_assistant.pdf_text import MAX_BYTES, LeaseFileError, extract_pages
from lease_assistant.verify import VerifiedLease, verify_fields

app = FastAPI(title="UVA lease assistant")


class LeaseReport(BaseModel):
    lease: VerifiedLease
    cost: CostEstimate
    notice: str = "This explains your lease. It is not legal advice."


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    """FastAPI's default response repeats the input, which could be lease text."""
    fields = [str(problem["loc"][-1]) for problem in error.errors()]
    detail = {"code": "invalid_request", "message": "Check these fields.", "fields": fields}
    return JSONResponse({"detail": detail}, status_code=422)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/leases/check")
def check_lease(
    file: Annotated[UploadFile, File(description="The lease as a PDF")],
    tenants: Annotated[int, Form(ge=1, le=20, description="People sharing the rent")] = 1,
) -> LeaseReport:
    """Read a lease, keep only values backed by its text, and work out one person's cost."""
    # One extra byte is enough for extract_pages to see that the file is too large.
    data = file.file.read(MAX_BYTES + 1)
    try:
        pages = extract_pages(data)
        fields = extract_fields(pages)
    except LeaseFileError as error:
        raise HTTPException(422, {"code": error.code, "message": error.message}) from None
    except ExtractionError:
        message = "We could not analyze this lease right now. Please try again."
        raise HTTPException(502, {"code": "analysis_failed", "message": message}) from None

    lease = verify_fields(fields, pages)
    return LeaseReport(lease=lease, cost=estimate_cost(lease.fields, tenants))
