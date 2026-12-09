"""Vercel's entry point for the hosted live demo's backend (Phase 5 step 7, decision 0026).

Vercel looks for the FastAPI app from the repository root; Dockhand's code lives in src/.
This adds src/ to the import path and hands Vercel the real app. Locally, run uvicorn on
dockhand.api.main:app as before.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from dockhand.api.main import app  # noqa: E402 - must come after the import path is set

__all__ = ["app"]
