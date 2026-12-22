"""HTTP entry point."""

from fastapi import FastAPI

app = FastAPI(title="UVA lease assistant")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
