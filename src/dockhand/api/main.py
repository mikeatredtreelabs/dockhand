"""The FastAPI application.

Run locally with:  uv run uvicorn dockhand.api.main:app --reload
"""

from fastapi import FastAPI

app = FastAPI(title="Dockhand")


@app.get("/health")
def health() -> dict[str, str]:
    """Report that the API is running. Used by CI, Docker and later the hosting platform."""
    return {"status": "ok"}
