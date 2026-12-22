# UVA lease assistant

Helps UVA students understand an off-Grounds lease before they sign it. Upload a PDF lease and get its key terms, each with the exact lease text and page number, plus one person's real monthly cost.

It explains and quotes. It is not legal advice.

**Status:** early development. The backend runs locally. Accuracy has not been measured on real leases yet.

## How it works

1. `pdf_text.py` reads the PDF page by page and rejects files it cannot read.
2. `extract.py` asks a model for the key terms. Each one needs a quote and a page, or is "not found".
3. `verify.py` checks in code that every quote is on its cited page, and that amounts and dates appear in their quotes. Values that fail are dropped.
4. `cost.py` works out the monthly cost in code. The model never does the arithmetic.

Some details still rely on the model's reading: fee and utility names, who pays, how often a fee is charged, whether it is required, and whether an amount is per person.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and an API key for a model that supports structured outputs.

```bash
uv sync
cp .env.example .env   # then fill in both values
uv run --env-file .env fastapi dev src/lease_assistant/api.py
```

Open http://127.0.0.1:8000/docs to upload a lease. The lease text is sent to the model provider, so use an invented or redacted lease.

## Check it

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```
