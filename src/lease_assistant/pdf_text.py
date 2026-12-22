"""Turns an uploaded PDF into page-numbered text.

Uploads are untrusted, so every failure becomes a LeaseFileError with a fixed
message. Error messages never contain anything read from the file.
"""

import logging
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import DependencyError

from lease_assistant.models import PageText

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 100
# PDF viewers accept a little junk before the header, so look slightly past the start.
HEADER_SEARCH_BYTES = 1024
# A typed lease page has well over 1,000 characters. A scanned page has none, or only a
# short stamp such as an e-signature ID. Averaging over the whole document lets a typed
# lease pass with a scanned signature page, while a scan with stamps still fails.
MIN_AVERAGE_CHARS_PER_PAGE = 100

MESSAGES = {
    "empty": "This file is empty. Download the lease again and upload the new copy.",
    "too_large": f"This file is over {MAX_BYTES // (1024 * 1024)} MB. Upload a smaller PDF.",
    "too_many_pages": f"This PDF has more than {MAX_PAGES} pages. Upload only the lease pages.",
    "not_a_pdf": "This file is not a PDF. Save or export the lease as a PDF and upload that.",
    "encrypted": (
        "This PDF is locked. Open it, print it to a new PDF without a password, "
        "and upload the new file."
    ),
    "unreadable": (
        "This PDF is damaged or in a format we cannot read. "
        "Download it again, or ask the landlord for a new copy."
    ),
    "scanned": (
        "This PDF has almost no readable text, so it is probably a scan or photos. "
        "Ask the landlord for the original digital PDF."
    ),
}

# pypdf's warnings can quote bytes from the file, and lease content must not be logged.
logging.getLogger("pypdf").setLevel(logging.CRITICAL)


class LeaseFileError(Exception):
    """An upload we cannot use, with a message that is safe to show the student."""

    def __init__(self, code: str) -> None:
        self.code = code
        self.message = MESSAGES[code]
        super().__init__(self.message)


def extract_pages(data: bytes) -> list[PageText]:
    """Return every page in order. Blank pages are kept with empty text."""
    if not data:
        raise LeaseFileError("empty")
    if len(data) > MAX_BYTES:
        raise LeaseFileError("too_large")
    if b"%PDF-" not in data[:HEADER_SEARCH_BYTES]:
        raise LeaseFileError("not_a_pdf")

    try:
        pages = _read_pages(data)
    except LeaseFileError:
        raise
    except Exception:
        # pypdf documents that broken files can raise almost any exception type.
        # "from None" keeps the original error, which may quote the file, out of tracebacks.
        raise LeaseFileError("unreadable") from None

    characters = sum(len("".join(page.text.split())) for page in pages)
    if characters < MIN_AVERAGE_CHARS_PER_PAGE * len(pages):
        raise LeaseFileError("scanned")
    return pages


def _read_pages(data: bytes) -> list[PageText]:
    try:
        reader = PdfReader(BytesIO(data))
        # An empty password succeeds for files that any viewer opens without asking.
        if reader.is_encrypted and not reader.decrypt(""):
            raise LeaseFileError("encrypted")

        page_count = len(reader.pages)
        if page_count == 0:
            raise LeaseFileError("unreadable")
        if page_count > MAX_PAGES:
            raise LeaseFileError("too_many_pages")

        return [
            PageText(page=number, text=page.extract_text().strip())
            for number, page in enumerate(reader.pages, start=1)
        ]
    except DependencyError as error:
        # AES-encrypted files need pypdf's optional crypto package.
        raise LeaseFileError("encrypted" if "AES" in str(error) else "unreadable") from None
