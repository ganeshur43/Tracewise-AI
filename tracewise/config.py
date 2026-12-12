"""Central configuration for TraceWise AI."""

from __future__ import annotations

import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("TRACEWISE_DATA_DIR", str(APP_ROOT)))
RESULTS_DIR = Path(os.getenv("TRACEWISE_RESULTS_DIR", str(DATA_DIR / "results")))
DATABASE_URL = os.getenv(
    "TRACEWISE_DATABASE_URL", f"sqlite:///{DATA_DIR / 'tracewise.db'}"
)
API_KEY = os.getenv("TRACEWISE_API_KEY") or None
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "TRACEWISE_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]


def resolve_benchmark_path(filename: str = "benchmark.json") -> Path:
    return RESULTS_DIR / filename
