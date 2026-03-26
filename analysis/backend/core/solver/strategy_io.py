"""Strategy table serialization and loading.

Saves and loads the CFR strategy table to/from a compact binary format
using pickle + gzip compression.
"""

from __future__ import annotations

import gzip
import logging
import os
import pickle
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Default strategy file path
_DATA_DIR = Path(__file__).parent / "data"
DEFAULT_STRATEGY_PATH = _DATA_DIR / "cfr_strategy.bin"


def save_strategy(
    strategy_table: dict[str, list[float]],
    path: str | Path | None = None,
    metadata: dict[str, Any] | None = None,
) -> Path:
    """Save strategy table to a compressed binary file.

    Args:
        strategy_table: info_set_key -> action probability distribution.
        path: Output file path. Defaults to data/cfr_strategy.bin.
        metadata: Optional metadata (iterations, stack size, etc.).

    Returns:
        Path to the saved file.
    """
    if path is None:
        path = DEFAULT_STRATEGY_PATH

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "version": 1,
        "strategy": strategy_table,
        "metadata": metadata or {},
    }

    with gzip.open(path, "wb", compresslevel=6) as f:
        pickle.dump(payload, f, protocol=pickle.HIGHEST_PROTOCOL)

    size_mb = path.stat().st_size / (1024 * 1024)
    logger.info(
        "Strategy saved: %s (%.1f MB, %d info sets)",
        path, size_mb, len(strategy_table),
    )
    return path


def load_strategy(
    path: str | Path | None = None,
) -> tuple[dict[str, list[float]], dict[str, Any]]:
    """Load strategy table from a compressed binary file.

    Args:
        path: Input file path. Defaults to data/cfr_strategy.bin.

    Returns:
        Tuple of (strategy_table, metadata).

    Raises:
        FileNotFoundError: If the strategy file doesn't exist.
    """
    if path is None:
        path = DEFAULT_STRATEGY_PATH

    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Strategy file not found: {path}")

    with gzip.open(path, "rb") as f:
        payload = pickle.load(f)

    version = payload.get("version", 0)
    if version != 1:
        logger.warning("Unknown strategy version: %d", version)

    strategy = payload.get("strategy", {})
    metadata = payload.get("metadata", {})

    logger.info(
        "Strategy loaded: %s (%d info sets)",
        path, len(strategy),
    )
    return strategy, metadata


def strategy_exists(path: str | Path | None = None) -> bool:
    """Check if a strategy file exists."""
    if path is None:
        path = DEFAULT_STRATEGY_PATH
    return Path(path).exists()
