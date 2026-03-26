"""Pre-solve cache: stores and retrieves pre-computed solver strategies.

Scenarios are keyed by (street, texture, position, facing, spr_bucket, hand_bucket).
Each entry is a 7-float strategy vector aligned with SubgameActionLabel:
  [FOLD, CHECK, CALL, RAISE_HALF, RAISE_POT, RAISE_2X, ALLIN]

Storage: single gzip-compressed pickle file (~100KB for ~3600 scenarios).
Loaded into memory once at server start for microsecond lookups.
"""

from __future__ import annotations

import gzip
import logging
import pickle
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Default cache file location
_DEFAULT_CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "presolve"
_DEFAULT_CACHE_FILE = _DEFAULT_CACHE_DIR / "presolve_cache.pkl.gz"


@dataclass(frozen=True)
class PresolveKey:
    """Composite key identifying a pre-solve scenario."""

    street: str        # "flop", "turn", "river"
    texture: str       # board texture from classify_board()
    position: str      # "IP" or "OOP"
    facing: str        # "check" or "bet"
    spr_bucket: int    # 0=low(<2), 1=mid(2-6), 2=high(>6)
    hand_bucket: int   # 0-4 (AIR to MONSTER)

    def to_key_string(self) -> str:
        """Convert to a flat string key for dict lookup."""
        return f"{self.street}|{self.texture}|{self.position}|{self.facing}|{self.spr_bucket}|{self.hand_bucket}"

    @staticmethod
    def from_key_string(s: str) -> PresolveKey:
        """Parse a flat string key back into a PresolveKey."""
        parts = s.split("|")
        return PresolveKey(
            street=parts[0],
            texture=parts[1],
            position=parts[2],
            facing=parts[3],
            spr_bucket=int(parts[4]),
            hand_bucket=int(parts[5]),
        )


@dataclass
class PresolveResult:
    """Pre-computed strategy for a scenario."""

    strategy: list[float]  # 7 floats: [FOLD, CHECK, CALL, RAISE_HALF, RAISE_POT, RAISE_2X, ALLIN]
    iterations: int = 0    # how many CFR iterations were used
    confidence: float = 0.0  # strategy stability metric (0-1)
    samples: int = 1       # how many board samples were averaged


class PresolveCache:
    """In-memory cache of pre-solved strategies (singleton).

    Usage:
        cache = PresolveCache.get_instance()
        result = cache.lookup(key)
        if result:
            strategy = result.strategy
    """

    _instance: PresolveCache | None = None

    def __init__(self) -> None:
        self._cache: dict[str, PresolveResult] = {}
        self._loaded = False

    @classmethod
    def get_instance(cls) -> PresolveCache:
        """Return the singleton instance, creating if needed."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @property
    def size(self) -> int:
        """Number of cached scenarios."""
        return len(self._cache)

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def store(self, key: PresolveKey, result: PresolveResult) -> None:
        """Store a pre-solve result."""
        self._cache[key.to_key_string()] = result

    def lookup(self, key: PresolveKey) -> PresolveResult | None:
        """Look up a pre-solved strategy. Returns None on miss."""
        return self._cache.get(key.to_key_string())

    def save(self, path: Path | None = None) -> None:
        """Save cache to a gzip-compressed pickle file."""
        dest = path or _DEFAULT_CACHE_FILE
        dest.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(dest, "wb") as f:
            pickle.dump(self._cache, f, protocol=pickle.HIGHEST_PROTOCOL)
        logger.info("PresolveCache: saved %d entries to %s", len(self._cache), dest)

    def load(self, path: Path | None = None) -> bool:
        """Load cache from a gzip-compressed pickle file.

        Returns True if loaded successfully, False if file not found.
        """
        src = path or _DEFAULT_CACHE_FILE
        if not src.exists():
            logger.info("PresolveCache: no cache file at %s", src)
            self._loaded = False
            return False
        try:
            with gzip.open(src, "rb") as f:
                self._cache = pickle.load(f)
            self._loaded = True
            logger.info("PresolveCache: loaded %d entries from %s", len(self._cache), src)
            return True
        except Exception:
            logger.exception("PresolveCache: failed to load %s", src)
            self._loaded = False
            return False

    def clear(self) -> None:
        """Clear all cached entries."""
        self._cache.clear()
        self._loaded = False
