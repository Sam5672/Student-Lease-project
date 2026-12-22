import logging
from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.errors import LimitReachedError
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from lease_assistant import pdf_text
from lease_assistant.pdf_text import LeaseFileError, extract_pages

LEASE_LINES = [
    "Tenant Testy McSample rents Unit 0 at 123 Imaginary Lane, Nowhereville.",
    "Rent is $900 per month, due on the first day of each month.",
    "The security deposit is $900 and is returned within 45 days.",
]


def make_pdf(*pages: list[str] | None) -> bytes:
    """Build a PDF. Each page is a list of lines, or None for a page that is only an image."""
    output = BytesIO()
    canvas = Canvas(output)
    for lines in pages:
        if lines is None:
            canvas.drawImage(gray_image(), 50, 50, width=400, height=600)
        else:
            for row, line in enumerate(lines):
                canvas.drawString(50, 750 - 20 * row, line)
        canvas.showPage()
    canvas.save()
    return output.getvalue()


def gray_image() -> ImageReader:
    return ImageReader(BytesIO(b"P5 2 2 255\n" + b"\x80" * 4))


def encrypt(data: bytes, user_password: str) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(BytesIO(data)))
    writer.encrypt(user_password, owner_password="invented-owner", algorithm="RC4-128")  # noqa: S106
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def error_for(data: bytes) -> LeaseFileError:
    with pytest.raises(LeaseFileError) as caught:
        extract_pages(data)
    return caught.value


def test_pages_come_back_in_order():
    pages = extract_pages(make_pdf(*[[f"Section {n}", *LEASE_LINES] for n in (1, 2, 3)]))

    assert [page.page for page in pages] == [1, 2, 3]
    for page in pages:
        assert page.text.startswith(f"Section {page.page}")
        assert LEASE_LINES[1] in page.text


def test_blank_middle_page_keeps_its_number():
    pages = extract_pages(make_pdf(LEASE_LINES, [], ["Last page", *LEASE_LINES]))

    assert [page.page for page in pages] == [1, 2, 3]
    assert pages[1].text == ""
    assert pages[2].text.startswith("Last page")


def test_scanned_signature_page_is_accepted():
    pages = extract_pages(make_pdf(LEASE_LINES, LEASE_LINES, None))

    assert len(pages) == 3
    assert pages[2].text == ""


def test_empty_password_is_accepted():
    pages = extract_pages(encrypt(make_pdf(LEASE_LINES), user_password=""))

    assert LEASE_LINES[1] in pages[0].text


def test_exactly_the_page_limit_is_accepted():
    assert len(extract_pages(make_pdf(*[LEASE_LINES] * pdf_text.MAX_PAGES))) == pdf_text.MAX_PAGES


def test_size_limit_is_checked_before_parsing(monkeypatch):
    def fail(*args):
        pytest.fail("parsed a file that is too large")

    monkeypatch.setattr(pdf_text, "PdfReader", fail)

    assert error_for(b"%PDF-" + b"0" * pdf_text.MAX_BYTES).code == "too_large"


# The encryption settings of an AES-256 file, which pypdf cannot open without a crypto package.
AES_PDF = (
    b"%PDF-2.0\n1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n"
    b"2 0 obj\n<</Type/Pages/Kids[]/Count 0>>\nendobj\n"
    b"3 0 obj\n<</Filter/Standard/V 5/R 6/Length 256/P -4/StmF/StdCF/StrF/StdCF"
    b"/CF<</StdCF<</CFM/AESV3/Length 32>>>>"
    b"/O<"
    + b"00" * 48
    + b">/U<"
    + b"00" * 48
    + b">/OE<"
    + b"00" * 32
    + b">/UE<"
    + b"00" * 32
    + b">"
    b"/Perms<" + b"00" * 16 + b">>>\nendobj\n"
    b"trailer\n<</Root 1 0 R/Encrypt 3 0 R/Size 4>>\nstartxref\n0\n%%EOF"
)


@pytest.mark.parametrize(
    ("code", "data"),
    [
        ("empty", b""),
        ("not_a_pdf", b"Rent is $900 per month"),
        ("too_many_pages", make_pdf(*[LEASE_LINES] * (pdf_text.MAX_PAGES + 1))),
        ("encrypted", encrypt(make_pdf(LEASE_LINES), user_password="invented-user")),  # noqa: S106
        ("encrypted", AES_PDF),
        ("unreadable", b"%PDF-1.7\nTesty McSample"),
        ("unreadable", make_pdf(LEASE_LINES)[:300]),
        ("scanned", make_pdf(None, None)),
        ("scanned", make_pdf(["Envelope ID: INVENTED-0000"], ["Envelope ID: INVENTED-0000"])),
    ],
)
def test_unusable_files_have_a_code_and_message(code, data):
    error = error_for(data)

    assert error.code == code
    assert error.message == pdf_text.MESSAGES[code]


@pytest.mark.parametrize("failure", [LimitReachedError, KeyError, RecursionError])
def test_parser_failures_hide_file_contents(monkeypatch, failure):
    def fail(*args):
        raise failure("Testy McSample")

    monkeypatch.setattr("pypdf.PageObject.extract_text", fail)

    error = error_for(make_pdf(LEASE_LINES))

    assert error.code == "unreadable"
    assert "Testy" not in str(error)
    assert error.__suppress_context__


def test_parser_warnings_are_not_logged(caplog):
    with caplog.at_level(logging.WARNING):
        error_for(b"Testy %PDF-1.7 broken")

    assert caplog.text == ""
