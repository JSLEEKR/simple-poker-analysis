"""Application configuration."""

from __future__ import annotations

from pathlib import Path

# Project root
BASE_DIR = Path(__file__).resolve().parent.parent

# Logs directory
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

# Default memory limit per worker (MB)
DEFAULT_MEMORY_LIMIT_MB = 512

# Default parallel workers
DEFAULT_NUM_WORKERS = 4

# CORS origins
CORS_ORIGINS = [
    "http://localhost:5174",
    "http://localhost:5173",
    "http://127.0.0.1:5174",
    "http://127.0.0.1:5173",
    "http://localhost:8002",
]
