"""RangeManager — Load RYE preflop ranges and expand to concrete card combos.

Reads the directory tree under ``solver/data/rye_ranges/`` and provides
per-category handlers for all 9 RYE directories:

  01_Openraising:             bb-tier → position.json
  02_Flatting & 3Betting:     bb-tier → "defender vs opener.json" + color filter
  03_Rejamming:               "position vs/" → opponent.json
  04_Calling Rejams:          "position vs/" → opponent.json
  05_HU:                      scenario subdir → bb-range.json
  06_Squeezing:               scenario subdir → "pos vs opener_caller.json"
  07_Multi-way:               bb-tier → "pos vs opener open & caller flat.json"
  08_4B & Cold Calling 3B:    bb-tier → "range vs 3b_open.json"
  09_Defending:               scenario subdir → "vs Xx.json" or bb-range.json

Usage::

    rm = RangeManager.get_instance()
    hands = rm.get_range("UTG", effective_bb=58, category="openraising")
    combos = rm.expand_to_combos(hands, dead_cards={Card(14, Suit.SPADES), ...})
"""

from __future__ import annotations

import json
import logging
import re
from itertools import combinations
from pathlib import Path
from typing import ClassVar

from backend.core.engine.deck import Card, Suit

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_RANGES_DIR = Path(__file__).resolve().parent / "data" / "rye_ranges"

# Canonical rank char → int (matches deck.py _STR_RANK)
_RANK_MAP: dict[str, int] = {
    "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8,
    "9": 9, "T": 10, "J": 11, "Q": 12, "K": 13, "A": 14,
}

_ALL_SUITS = [Suit.SPADES, Suit.HEARTS, Suit.DIAMONDS, Suit.CLUBS]

# Game-engine position label → RYE JSON position key
_POS_ENGINE_TO_RYE: dict[str, str] = {
    "BTN": "BU",
    "BTN/SB": "SB",  # 2-player heads-up
    "SB": "SB",
    "BB": "BB",
    "UTG": "UTG",
    "UTG+1": "UTG+1",
    "UTG+2": "UTG+2",
    "MP": "MP",
    "HJ": "HJ",
    "CO": "CO",
}

# Fallback chain for vs-positions when matchup file is missing.
# RYE data (8-max) lacks UTG+2 matchups; fall back to nearest position.
_VS_POSITION_FALLBACK: dict[str, list[str]] = {
    "UTG+2": ["UTG+1", "MP"],
}

# Folder name prefix → canonical category key
_CATEGORY_DIRS: dict[str, str] = {
    "openraising": "01_Openraising",
    "flatting": "02_Flatting & 3Betting",
    "3betting": "02_Flatting & 3Betting",
    "rejamming": "03_Rejamming",
    "calling_rejams": "04_Calling Rejams",
    "hu": "05_HU",
    "squeezing": "06_Squeezing",
    "multiway": "07_Multi-way",
    "4bet": "08_4B _ Cold Calling 3B",
    "defending": "09_Defending",
}

# Category alias normalization
_CATEGORY_ALIASES: dict[str, str] = {
    "open": "openraising",
    "openraise": "openraising",
    "flat": "flatting",
    "3bet": "3betting",
    "rejam": "rejamming",
    "call_rejam": "calling_rejams",
    "heads_up": "hu",
    "squeeze": "squeezing",
    "multi_way": "multiway",
    "4b": "4bet",
    "defend": "defending",
}


# ---------------------------------------------------------------------------
# Position helpers
# ---------------------------------------------------------------------------

def _normalize_pos(pos: str) -> str:
    """Normalize a position string to standard form."""
    _NORM: dict[str, str] = {
        "BU": "BU", "BTN": "BU", "BUTTON": "BU",
        "SB": "SB", "BB": "BB",
        "UTG": "UTG",
        "UTG+1": "UTG+1", "UTG1": "UTG+1",
        "UTG+2": "UTG+2", "UTG2": "UTG+2",
        "EP+2": "UTG+2", "EP+1": "UTG+1",
        "MP": "MP",
        "HJ": "HJ", "CO": "CO",
    }
    return _NORM.get(pos.upper().strip().replace(" ", ""), pos.upper().strip())


def _pos_to_group(pos: str) -> str:
    """Classify a position into EP/MP/LP/SB/BB group."""
    norm = _normalize_pos(pos)
    if norm in ("UTG", "UTG+1", "UTG+2"):
        return "EP"
    if norm in ("MP", "HJ"):
        return "MP"
    if norm in ("CO", "BU"):
        return "LP"
    return norm  # SB, BB stay as-is


def _positions_match(a: str, b: str) -> bool:
    """Fuzzy-match two position labels (BU==BTN, UTG2==UTG+2, etc.)."""
    return _normalize_pos(a) == _normalize_pos(b)


def _text_has_position(text: str, pos: str) -> bool:
    """Check if text contains a position label (word-boundary aware)."""
    norm = _normalize_pos(pos)
    # All aliases that map to the same normalized position
    aliases: dict[str, list[str]] = {
        "BU": ["BU", "BTN", "BUTTON"],
        "SB": ["SB"],
        "BB": ["BB"],
        "UTG": ["UTG"],
        "UTG+1": ["UTG+1", "UTG1", "UTG\\+1"],
        "UTG+2": ["UTG+2", "UTG2", "UTG\\+2", "EP\\+2"],
        "MP": ["MP"],
        "HJ": ["HJ"],
        "CO": ["CO"],
    }
    for alias in aliases.get(norm, [norm]):
        # Word boundary: not preceded/followed by letter
        pattern = r"(?<![A-Za-z])" + alias + r"(?![A-Za-z])"
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def _text_has_group(text: str, group: str) -> bool:
    """Check if text mentions a position group label (EP, MP, LP, etc.).

    Handles combined patterns like 'EP_MP', 'CO_BU', 'BU_CO'.
    """
    text_upper = text.upper()
    if group.upper() in text_upper:
        return True
    # LP is not used in file names; check CO/BU individually
    if group == "LP":
        return "CO" in text_upper or "BU" in text_upper or "BTN" in text_upper
    return False


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _parse_bb_from_dirname(name: str) -> int | None:
    """Extract the bb number from a directory name like '02_60bb' or '05_20bb'."""
    m = re.search(r"(\d+)\s*bb", name, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _parse_bb_range_from_filename(stem: str) -> tuple[int, int] | None:
    """Parse a bb range from file name like '25-30bb', '30bb-40bb', '50bb+'.

    Returns (lo, hi) or None.  For '50bb+', returns (50, 9999).
    """
    # "50bb+" style
    m = re.search(r"(\d+)\s*bb\s*\+", stem)
    if m:
        return (int(m.group(1)), 9999)
    # "25-30bb" or "30bb-40bb" style
    m = re.search(r"(\d+)\s*(?:bb)?\s*[-_]\s*(\d+)\s*(?:bb)?", stem)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return (min(lo, hi), max(lo, hi))
    return None


def _parse_hand_notation(hand: str) -> tuple[int, int, str]:
    """Parse 'AA', 'AKs', 'AKo' → (rank_hi, rank_lo, type).

    type is 'pair', 'suited', or 'offsuit'.
    """
    if len(hand) == 2:
        r = _RANK_MAP.get(hand[0])
        if r is None:
            raise ValueError(f"Unknown rank in hand '{hand}'")
        return (r, r, "pair")
    elif len(hand) == 3:
        r1 = _RANK_MAP.get(hand[0])
        r2 = _RANK_MAP.get(hand[1])
        if r1 is None or r2 is None:
            raise ValueError(f"Unknown rank in hand '{hand}'")
        suffix = hand[2]
        hi, lo = max(r1, r2), min(r1, r2)
        if suffix == "s":
            return (hi, lo, "suited")
        elif suffix == "o":
            return (hi, lo, "offsuit")
        else:
            raise ValueError(f"Unknown suffix '{suffix}' in hand '{hand}'")
    else:
        raise ValueError(f"Invalid hand notation: '{hand}'")


# ---------------------------------------------------------------------------
# RangeManager
# ---------------------------------------------------------------------------

class RangeManager:
    """Singleton that loads and caches RYE range files."""

    _instance: ClassVar[RangeManager | None] = None

    def __init__(self) -> None:
        # category_key → [(bb_tier, dir_path)]  sorted descending by bb
        self._stack_tiers: dict[str, list[tuple[int, Path]]] = {}
        # file path → parsed JSON (cached)
        self._file_cache: dict[str, dict] = {}
        self._loaded = False

    # --- Singleton -----------------------------------------------------------

    @classmethod
    def get_instance(cls) -> RangeManager:
        if cls._instance is None:
            cls._instance = cls()
            cls._instance._scan_directory()
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        """Reset singleton (for tests)."""
        cls._instance = None

    # --- Directory scanning --------------------------------------------------

    def _scan_directory(self) -> None:
        """Walk rye_ranges/ and build the stack-tier index for bb-tier categories."""
        if self._loaded:
            return
        if not _RANGES_DIR.is_dir():
            logger.warning("RYE ranges directory not found: %s", _RANGES_DIR)
            self._loaded = True
            return

        for cat_key, dir_name in _CATEGORY_DIRS.items():
            cat_path = _RANGES_DIR / dir_name
            if not cat_path.is_dir():
                continue
            tiers: list[tuple[int, Path]] = []
            for child in sorted(cat_path.iterdir()):
                if not child.is_dir():
                    continue
                bb = _parse_bb_from_dirname(child.name)
                if bb is not None:
                    tiers.append((bb, child))
            tiers.sort(key=lambda t: t[0], reverse=True)
            if tiers:
                self._stack_tiers[cat_key] = tiers

        self._loaded = True
        total_cats = len(self._stack_tiers)
        total_tiers = sum(len(v) for v in self._stack_tiers.values())
        logger.info(
            "RangeManager scanned %d categories with bb-tiers, %d total tiers",
            total_cats, total_tiers,
        )

    # --- Stack-size matching -------------------------------------------------

    def _find_stack_dir(self, category: str, effective_bb: int) -> Path | None:
        """Return the directory for the best-matching bb stack tier.

        Picks the highest tier whose bb <= effective_bb.
        Falls back to the lowest available tier.
        """
        tiers = self._stack_tiers.get(category, [])
        if not tiers:
            return None
        for bb, path in tiers:
            if bb <= effective_bb:
                return path
        return tiers[-1][1]

    # --- Main entry point ----------------------------------------------------

    def get_range(
        self,
        position: str,
        effective_bb: int = 100,
        category: str = "openraising",
        vs_position: str | None = None,
        filter_action: str | None = None,
        # Extended context for specific categories
        raise_size: float | None = None,
        is_multiway: bool = False,
        opener_position: str | None = None,
        caller_position: str | None = None,
        vs_action: str | None = None,
        num_players: int = 9,
    ) -> list[str]:
        """Return included hand list for a position/stack/category.

        Args:
            position: Game-engine position label (BTN, SB, BB, UTG, ...).
            effective_bb: Effective stack in big blinds.
            category: Action category key (openraising, flatting, 3betting,
                      rejamming, calling_rejams, hu, squeezing, multiway,
                      4bet, defending).
            vs_position: Opponent's position (opener for flat/3bet,
                         3bettor for rejam, etc).
            filter_action: Color-group filter:
                "call" -> Call/Flat colors only
                "raise" -> 3B/Jam/Raise colors only
                None -> all included hands
            raise_size: For defending — raise multiplier (2.0, 2.5, 3.0).
            is_multiway: For defending — multiway pot flag.
            opener_position: For squeezing/multiway — who opened.
            caller_position: For squeezing/multiway — who flat-called.
            vs_action: For HU — "raise" or "limp".
            num_players: Total non-eliminated players at table.

        Returns:
            List of hand notations like ["AA", "AKs", "KK", ...].
            Empty list if no matching file found.
        """
        # Normalize category key
        cat = category.lower().replace(" ", "_").replace("-", "_")
        cat = _CATEGORY_ALIASES.get(cat, cat)

        if cat == "openraising":
            return self._get_openraising(position, effective_bb, filter_action)
        elif cat in ("flatting", "3betting"):
            return self._get_flatting_3betting(
                position, effective_bb, vs_position, filter_action, cat,
            )
        elif cat == "rejamming":
            return self._get_rejamming(position, vs_position, filter_action)
        elif cat == "calling_rejams":
            return self._get_calling_rejams(position, vs_position, filter_action)
        elif cat == "hu":
            return self._get_hu(position, effective_bb, vs_action, filter_action)
        elif cat == "squeezing":
            return self._get_squeezing(
                position, effective_bb, opener_position, caller_position,
                filter_action,
            )
        elif cat == "multiway":
            return self._get_multiway(
                position, effective_bb, opener_position, caller_position,
                filter_action,
            )
        elif cat == "4bet":
            return self._get_4bet(
                position, effective_bb, vs_position, opener_position,
                filter_action,
            )
        elif cat == "defending":
            return self._get_defending(
                position, effective_bb, vs_position, raise_size,
                is_multiway, vs_action, filter_action,
            )
        else:
            logger.warning("Unknown range category: %s", category)
            return []

    def get_range_weighted(
        self,
        position: str,
        effective_bb: int = 100,
        category: str = "openraising",
        vs_position: str | None = None,
        filter_action: str | None = None,
    ) -> dict[str, float]:
        """Return {hand: weight} for a position/stack/category.

        Same routing as ``get_range`` but returns weight info (0.0-1.0)
        for mixed-strategy hands.  Only supports categories used by the
        preflop decision engine (openraising, flatting, 3betting).
        """
        cat = category.lower().replace(" ", "_").replace("-", "_")
        cat = _CATEGORY_ALIASES.get(cat, cat)

        if cat == "openraising":
            return self._get_openraising_weighted(
                position, effective_bb, filter_action,
            )
        elif cat in ("flatting", "3betting"):
            return self._get_flatting_3betting_weighted(
                position, effective_bb, vs_position, filter_action, cat,
            )
        # Other categories: fall back to unweighted (weight=1.0)
        hands = self.get_range(
            position=position, effective_bb=effective_bb,
            category=category, vs_position=vs_position,
            filter_action=filter_action,
        )
        return {h: 1.0 for h in hands}

    # =====================================================================
    # Category handlers
    # =====================================================================

    # --- 01: Openraising -----------------------------------------------------

    def _get_openraising(
        self, position: str, effective_bb: int, filter_action: str | None,
    ) -> list[str]:
        """01_Openraising: bb-tier → position.json"""
        stack_dir = self._find_stack_dir("openraising", effective_bb)
        if stack_dir is None:
            return []
        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)
        json_path = self._find_file_by_position(stack_dir, rye_pos)
        if json_path is None:
            return []
        return self._extract_hands(json_path, filter_action)

    def _get_openraising_weighted(
        self, position: str, effective_bb: int, filter_action: str | None,
    ) -> dict[str, float]:
        """01_Openraising weighted variant."""
        stack_dir = self._find_stack_dir("openraising", effective_bb)
        if stack_dir is None:
            return {}
        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)
        json_path = self._find_file_by_position(stack_dir, rye_pos)
        if json_path is None:
            return {}
        return self._extract_hands_weighted(json_path, filter_action)

    # --- 02: Flatting & 3Betting ---------------------------------------------

    def _get_flatting_3betting(
        self, position: str, effective_bb: int,
        vs_position: str | None, filter_action: str | None,
        sub_category: str = "flatting",
    ) -> list[str]:
        """02_Flatting & 3Betting: bb-tier → 'defender vs opener.json'

        Use filter_action="call" for flatting, "raise" for 3betting.
        Falls back to higher tiers if the matchup file is missing.
        """
        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)
        rye_vs = (
            _POS_ENGINE_TO_RYE.get(vs_position, vs_position)
            if vs_position else None
        )

        # Try exact tier first, then fall back to higher tiers
        tiers = self._stack_tiers.get("flatting", [])
        tried: set[str] = set()

        # 1st: best-matching tier
        stack_dir = self._find_stack_dir("flatting", effective_bb)
        if stack_dir is not None:
            tried.add(str(stack_dir))
            json_path = self._find_matchup_file(stack_dir, rye_pos, rye_vs)
            if json_path is not None:
                return self._extract_hands(json_path, filter_action)

        # 2nd: walk all tiers (highest first) looking for the matchup
        for _bb, tier_dir in tiers:
            if str(tier_dir) in tried:
                continue
            json_path = self._find_matchup_file(tier_dir, rye_pos, rye_vs)
            if json_path is not None:
                logger.debug(
                    "Flatting tier fallback: %s vs %s bb=%d → %s",
                    rye_pos, rye_vs, effective_bb, json_path.name,
                )
                return self._extract_hands(json_path, filter_action)

        # 3rd: vs-position fallback (e.g. UTG+2 → UTG+1)
        if rye_vs and rye_vs in _VS_POSITION_FALLBACK:
            for alt_vs in _VS_POSITION_FALLBACK[rye_vs]:
                tried.clear()
                stack_dir = self._find_stack_dir("flatting", effective_bb)
                if stack_dir is not None:
                    tried.add(str(stack_dir))
                    json_path = self._find_matchup_file(stack_dir, rye_pos, alt_vs)
                    if json_path is not None:
                        logger.debug(
                            "Flatting vs-fallback: %s vs %s → %s vs %s (%s)",
                            rye_pos, rye_vs, rye_pos, alt_vs, json_path.name,
                        )
                        return self._extract_hands(json_path, filter_action)
                for _bb, tier_dir in tiers:
                    if str(tier_dir) in tried:
                        continue
                    json_path = self._find_matchup_file(tier_dir, rye_pos, alt_vs)
                    if json_path is not None:
                        logger.debug(
                            "Flatting vs-fallback+tier: %s vs %s → %s vs %s (%s)",
                            rye_pos, rye_vs, rye_pos, alt_vs, json_path.name,
                        )
                        return self._extract_hands(json_path, filter_action)

        return []

    def _get_flatting_3betting_weighted(
        self, position: str, effective_bb: int,
        vs_position: str | None, filter_action: str | None,
        sub_category: str = "flatting",
    ) -> dict[str, float]:
        """02_Flatting & 3Betting weighted variant with tier fallback."""
        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)
        rye_vs = (
            _POS_ENGINE_TO_RYE.get(vs_position, vs_position)
            if vs_position else None
        )

        tiers = self._stack_tiers.get("flatting", [])
        tried: set[str] = set()

        stack_dir = self._find_stack_dir("flatting", effective_bb)
        if stack_dir is not None:
            tried.add(str(stack_dir))
            json_path = self._find_matchup_file(stack_dir, rye_pos, rye_vs)
            if json_path is not None:
                return self._extract_hands_weighted(json_path, filter_action)

        for _bb, tier_dir in tiers:
            if str(tier_dir) in tried:
                continue
            json_path = self._find_matchup_file(tier_dir, rye_pos, rye_vs)
            if json_path is not None:
                return self._extract_hands_weighted(json_path, filter_action)

        # vs-position fallback (e.g. UTG+2 → UTG+1)
        if rye_vs and rye_vs in _VS_POSITION_FALLBACK:
            for alt_vs in _VS_POSITION_FALLBACK[rye_vs]:
                tried.clear()
                stack_dir = self._find_stack_dir("flatting", effective_bb)
                if stack_dir is not None:
                    tried.add(str(stack_dir))
                    json_path = self._find_matchup_file(stack_dir, rye_pos, alt_vs)
                    if json_path is not None:
                        logger.debug(
                            "Flatting weighted vs-fallback: %s vs %s → %s vs %s (%s)",
                            rye_pos, rye_vs, rye_pos, alt_vs, json_path.name,
                        )
                        return self._extract_hands_weighted(json_path, filter_action)
                for _bb, tier_dir in tiers:
                    if str(tier_dir) in tried:
                        continue
                    json_path = self._find_matchup_file(tier_dir, rye_pos, alt_vs)
                    if json_path is not None:
                        logger.debug(
                            "Flatting weighted vs-fallback+tier: %s vs %s → %s vs %s (%s)",
                            rye_pos, rye_vs, rye_pos, alt_vs, json_path.name,
                        )
                        return self._extract_hands_weighted(json_path, filter_action)

        return {}

    # --- 03: Rejamming -------------------------------------------------------

    def _get_rejamming(
        self, position: str, vs_position: str | None,
        filter_action: str | None,
    ) -> list[str]:
        """03_Rejamming: 'position vs/' → opponent.json (no bb tiers)"""
        cat_path = _RANGES_DIR / _CATEGORY_DIRS["rejamming"]
        if not cat_path.is_dir():
            return []
        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)
        rye_vs = (
            _POS_ENGINE_TO_RYE.get(vs_position, vs_position)
            if vs_position else None
        )
        return self._get_pos_vs_dir(cat_path, rye_pos, rye_vs, filter_action)

    # --- 04: Calling Rejams --------------------------------------------------

    def _get_calling_rejams(
        self, position: str, vs_position: str | None,
        filter_action: str | None,
    ) -> list[str]:
        """04_Calling Rejams: 'position vs/' → opponent.json (no bb tiers)

        Handles combined files like '06_SB_BB_BU.json'.
        """
        cat_path = _RANGES_DIR / _CATEGORY_DIRS["calling_rejams"]
        if not cat_path.is_dir():
            return []
        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)
        rye_vs = (
            _POS_ENGINE_TO_RYE.get(vs_position, vs_position)
            if vs_position else None
        )
        return self._get_pos_vs_dir(cat_path, rye_pos, rye_vs, filter_action)

    # --- 05: HU (Heads-Up) --------------------------------------------------

    def _get_hu(
        self, position: str, effective_bb: int,
        vs_action: str | None, filter_action: str | None,
    ) -> list[str]:
        """05_HU: scenario subdir → bb-range file.

        Subdirs:
          01_25bb+ OOP       — out of position, 25bb+
          02_25bb+ from SB   — SB (in position), 25bb+
          03__25bb OOP       — out of position, <25bb
          04__25bb from SB   — SB, <25bb
        """
        cat_path = _RANGES_DIR / _CATEGORY_DIRS["hu"]
        if not cat_path.is_dir():
            return []

        rye_pos = _normalize_pos(_POS_ENGINE_TO_RYE.get(position, position))
        is_sb = rye_pos == "SB"

        # Pick scenario subdir
        if effective_bb >= 25:
            target = "from SB" if is_sb else "OOP"
            target_prefix = "25bb+"
        else:
            target = "from SB" if is_sb else "OOP"
            target_prefix = "_25bb"  # leading underscore means <25bb

        subdir = self._find_subdir_containing(
            cat_path, [target_prefix, target],
        )
        if subdir is None:
            return []

        # Find the best bb-range file
        best_file = self._match_bb_range_file(
            subdir, effective_bb, vs_action,
        )
        if best_file is None:
            return []
        return self._extract_hands(best_file, filter_action)

    # --- 06: Squeezing -------------------------------------------------------

    def _get_squeezing(
        self, position: str, effective_bb: int,
        opener_position: str | None, caller_position: str | None,
        filter_action: str | None,
    ) -> list[str]:
        """06_Squeezing: scenario subdir → 'pos vs opener_caller.json'

        Subdirs:
          01_Squeezing 40bb+
          02_Defending vs Squeeze as PFA 100bb
          03_Defending vs Squeeze as PFA 60bb
        """
        cat_path = _RANGES_DIR / _CATEGORY_DIRS["squeezing"]
        if not cat_path.is_dir():
            return []

        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)

        # Try each subdir, score files for best match
        for subdir in sorted(cat_path.iterdir()):
            if not subdir.is_dir():
                continue

            best_file = self._find_best_position_file(
                subdir, rye_pos, opener_position, caller_position,
            )
            if best_file is not None:
                return self._extract_hands(best_file, filter_action)

        return []

    # --- 07: Multi-way -------------------------------------------------------

    def _get_multiway(
        self, position: str, effective_bb: int,
        opener_position: str | None, caller_position: str | None,
        filter_action: str | None,
    ) -> list[str]:
        """07_Multi-way: bb-tier → 'pos vs opener open & caller flat.json'"""
        stack_dir = self._find_stack_dir("multiway", effective_bb)
        if stack_dir is None:
            return []

        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)

        best_file = self._find_best_position_file(
            stack_dir, rye_pos, opener_position, caller_position,
        )
        if best_file is None:
            return []
        return self._extract_hands(best_file, filter_action)

    # --- 08: 4B & Cold Calling 3B -------------------------------------------

    def _get_4bet(
        self, position: str, effective_bb: int,
        vs_position: str | None, opener_position: str | None,
        filter_action: str | None,
    ) -> list[str]:
        """08_4B & Cold Calling 3B: bb-tier → 'range vs 3b_open.json'

        File names are complex (e.g., 'MP-BB vs UTG-UTG2.json',
        'SB_BB vs CO_BU.json'). We score-match by position mentions.
        """
        stack_dir = self._find_stack_dir("4bet", effective_bb)
        if stack_dir is None:
            return []

        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)

        # Score each file by how many relevant positions match
        best_file = None
        best_score = 0

        for f in sorted(stack_dir.iterdir()):
            if not f.is_file() or f.suffix != ".json" or f.name.startswith("_"):
                continue
            stem = re.sub(r"^\d+_", "", f.stem).strip()

            # Split at "vs"
            parts = re.split(r"\s+vs\s+", stem, maxsplit=1, flags=re.IGNORECASE)
            left = parts[0] if parts else ""

            score = 0
            # Bot's position must appear in the left side (our range)
            if _text_has_position(left, rye_pos):
                score += 10
            else:
                # Also accept group match
                if _text_has_group(left, _pos_to_group(rye_pos)):
                    score += 5
                else:
                    continue  # position doesn't match at all

            # Bonus for vs_position / opener matching the right side
            if len(parts) > 1:
                right = parts[1]
                if vs_position and _text_has_position(right, vs_position):
                    score += 5
                if opener_position and _text_has_position(right, opener_position):
                    score += 3

            if score > best_score:
                best_score = score
                best_file = f

        if best_file is None:
            return []
        return self._extract_hands(best_file, filter_action)

    # --- 09: Defending -------------------------------------------------------

    def _get_defending(
        self, position: str, effective_bb: int,
        vs_position: str | None, raise_size: float | None,
        is_multiway: bool, vs_action: str | None,
        filter_action: str | None,
    ) -> list[str]:
        """09_Defending: scenario subdir → raise-size or bb-range file.

        Subdirs:
          01_BB vs EP Multiway   — files: vs 2x, 2.5x, 3x
          02_BB vs MP + CO_BU    — files: vs 2x, 2.5x, 3x
          03_BB vs SB Limp       — files: 15-20bb, 20-25bb, 30-40bb, etc.
        """
        cat_path = _RANGES_DIR / _CATEGORY_DIRS["defending"]
        if not cat_path.is_dir():
            return []

        rye_pos = _normalize_pos(_POS_ENGINE_TO_RYE.get(position, position))

        # Only BB has defending ranges in the data
        if rye_pos != "BB":
            logger.debug("Defending ranges only available for BB, got %s", rye_pos)
            return []

        # Determine which scenario subdir to use
        opener_group = _pos_to_group(vs_position) if vs_position else None

        # Check for SB limp scenario
        if vs_action == "limp" or (vs_position and _positions_match(vs_position, "SB")
                                    and raise_size is not None and raise_size <= 1.0):
            return self._defend_vs_limp(cat_path, effective_bb, filter_action)

        # EP opener (with multiway indicator in dir name)
        if opener_group == "EP" or (opener_group is None and is_multiway):
            result = self._defend_vs_raise_size(
                cat_path, "BB vs EP Multiway", raise_size, filter_action,
            )
            if result:
                return result

        # MP/LP opener
        if opener_group in ("MP", "LP", None):
            result = self._defend_vs_raise_size(
                cat_path, "BB vs MP", raise_size, filter_action,
            )
            if result:
                return result

        # SB opener (not limp — use vs raise scenario, closest is MP+CO_BU)
        if opener_group == "SB":
            return self._defend_vs_limp(cat_path, effective_bb, filter_action)

        # Fallback: try all subdirs, pick first match
        for subdir in sorted(cat_path.iterdir()):
            if not subdir.is_dir():
                continue
            for f in sorted(subdir.iterdir()):
                if f.is_file() and f.suffix == ".json" and not f.name.startswith("_"):
                    return self._extract_hands(f, filter_action)
        return []

    def _defend_vs_raise_size(
        self, cat_path: Path, subdir_keyword: str,
        raise_size: float | None, filter_action: str | None,
    ) -> list[str]:
        """Match a raise-size file (vs 2x, vs 2.5x, vs 3x) in a defending subdir."""
        subdir = self._find_subdir_containing(cat_path, [subdir_keyword])
        if subdir is None:
            return []

        target_size = raise_size or 2.5  # default 2.5x

        best_file = None
        best_diff = float("inf")

        for f in sorted(subdir.iterdir()):
            if not f.is_file() or f.suffix != ".json" or f.name.startswith("_"):
                continue
            m = re.search(r"(\d+\.?\d*)\s*x", f.stem, re.IGNORECASE)
            if m:
                file_size = float(m.group(1))
                diff = abs(file_size - target_size)
                if diff < best_diff:
                    best_diff = diff
                    best_file = f

        if best_file is None:
            # Fallback to first non-legend file
            best_file = self._first_json(subdir)
        if best_file is None:
            return []
        return self._extract_hands(best_file, filter_action)

    def _defend_vs_limp(
        self, cat_path: Path, effective_bb: int, filter_action: str | None,
    ) -> list[str]:
        """Match a bb-range file in the BB vs SB Limp subdir."""
        subdir = self._find_subdir_containing(cat_path, ["Limp"])
        if subdir is None:
            return []
        best_file = self._match_bb_range_file(subdir, effective_bb)
        if best_file is None:
            return []
        return self._extract_hands(best_file, filter_action)

    # =====================================================================
    # Shared lookup helpers
    # =====================================================================

    def _get_pos_vs_dir(
        self, cat_path: Path, rye_pos: str, rye_vs: str | None,
        filter_action: str | None,
    ) -> list[str]:
        """Shared logic for Rejamming / Calling Rejams.

        Structure: category/{position} vs/{opponent}.json
        """
        result = self._get_pos_vs_dir_inner(
            cat_path, rye_pos, rye_vs, filter_action,
        )
        if result:
            return result

        # vs-position fallback (e.g. UTG+2 → UTG+1)
        if rye_vs and rye_vs in _VS_POSITION_FALLBACK:
            for alt_vs in _VS_POSITION_FALLBACK[rye_vs]:
                result = self._get_pos_vs_dir_inner(
                    cat_path, rye_pos, alt_vs, filter_action,
                )
                if result:
                    logger.debug(
                        "pos_vs_dir vs-fallback: %s vs %s → %s vs %s",
                        rye_pos, rye_vs, rye_pos, alt_vs,
                    )
                    return result

        return []

    def _get_pos_vs_dir_inner(
        self, cat_path: Path, rye_pos: str, rye_vs: str | None,
        filter_action: str | None,
    ) -> list[str]:
        """Inner lookup for _get_pos_vs_dir (no fallback)."""
        for subdir in sorted(cat_path.iterdir()):
            if not subdir.is_dir():
                continue
            # Parse "01_SB vs" → "SB"
            subdir_name = re.sub(r"^\d+_", "", subdir.name)
            subdir_pos = subdir_name.replace(" vs", "").strip()
            if not _positions_match(subdir_pos, rye_pos):
                continue

            # Found the right position subdir
            if rye_vs:
                # Look for specific opponent file
                json_path = self._find_file_by_position(subdir, rye_vs)
                # Also try combined position files (e.g., "06_SB_BB_BU.json")
                if json_path is None:
                    json_path = self._find_combined_pos_file(subdir, rye_vs)
            else:
                json_path = self._first_json(subdir)

            if json_path is not None:
                return self._extract_hands(json_path, filter_action)

        return []

    def _find_combined_pos_file(
        self, directory: Path, rye_pos: str,
    ) -> Path | None:
        """Find files with combined positions like 'SB_BB_BU.json'."""
        for f in sorted(directory.iterdir()):
            if not f.is_file() or f.suffix != ".json" or f.name.startswith("_"):
                continue
            stem = re.sub(r"^\d+_", "", f.stem).strip()
            # Split by _ and check if any part matches
            parts = re.split(r"[_,]", stem)
            for part in parts:
                if _positions_match(part.strip(), rye_pos):
                    return f
        return None

    def _find_matchup_file(
        self, directory: Path, rye_pos: str, rye_vs: str | None,
    ) -> Path | None:
        """Find 'pos vs opponent.json' file in a directory.

        Handles naming like '01_BB vs SB.json', '17_MP vs UTG 3B only.json'.
        """
        if rye_vs is not None:
            for f in sorted(directory.iterdir()):
                if not f.is_file() or f.suffix != ".json" or f.name.startswith("_"):
                    continue
                stem = re.sub(r"^\d+_", "", f.stem).strip()
                m = re.match(r"(.+?)\s+vs\s+(.+)", stem, re.IGNORECASE)
                if not m:
                    continue
                left = m.group(1).strip()
                right = m.group(2).strip()
                # Right side may have suffixes like "3B only"
                right_pos = right.split()[0].strip()
                if (_positions_match(left, rye_pos)
                        and _positions_match(right_pos, rye_vs)):
                    return f
            return None

        # No vs specified — find simple position file
        return self._find_file_by_position(directory, rye_pos)

    def _find_best_position_file(
        self, directory: Path, rye_pos: str,
        opener: str | None, caller: str | None,
    ) -> Path | None:
        """Score-match files in a directory for multiway/squeezing scenarios.

        Scores by:
          +10 if bot's position matches the left side
          +5  if opener matches
          +5  if caller matches
          +3  for group-level matches
        """
        best_file = None
        best_score = 0

        opener_group = _pos_to_group(opener) if opener else None
        caller_group = _pos_to_group(caller) if caller else None

        for f in sorted(directory.iterdir()):
            if not f.is_file() or f.suffix != ".json" or f.name.startswith("_"):
                continue
            stem = re.sub(r"^\d+_", "", f.stem).strip()

            # Split at "vs"
            parts = re.split(r"\s+vs\s+", stem, maxsplit=1, flags=re.IGNORECASE)
            left = parts[0] if parts else ""
            right = parts[1] if len(parts) > 1 else ""

            # Bot position must be in left side
            score = 0
            if _text_has_position(left, rye_pos):
                score += 10
            elif _text_has_group(left, _pos_to_group(rye_pos)):
                score += 5
            else:
                continue

            # Opener matching in right side
            if opener and right:
                if _text_has_position(right, opener):
                    score += 5
                elif opener_group and _text_has_group(right, opener_group):
                    score += 3

            # Caller matching in right side
            if caller and right:
                if _text_has_position(right, caller):
                    score += 5
                elif caller_group and _text_has_group(right, caller_group):
                    score += 3

            if score > best_score:
                best_score = score
                best_file = f

        return best_file if best_score >= 10 else None

    # --- File finding utilities ----------------------------------------------

    def _find_file_by_position(
        self, directory: Path, rye_pos: str,
    ) -> Path | None:
        """Find a JSON file whose position label matches rye_pos.

        Handles naming patterns: '02_BU.json', '03_CO_ Beginner.json',
        '07_UTG1.json', '06_UTG+2.json'.
        """
        for f in sorted(directory.iterdir()):
            if not f.is_file() or f.suffix != ".json" or f.name.startswith("_"):
                continue
            stem = re.sub(r"^\d+_", "", f.stem).strip()
            # Take first token (before space or underscore)
            base = re.split(r"[\s_]", stem)[0].strip()
            if _positions_match(base, rye_pos):
                return f
        return None

    def _find_subdir_containing(
        self, parent: Path, keywords: list[str],
    ) -> Path | None:
        """Find a subdirectory whose name contains ALL given keywords."""
        for d in sorted(parent.iterdir()):
            if not d.is_dir():
                continue
            name_upper = d.name.upper()
            if all(kw.upper() in name_upper for kw in keywords):
                return d
        return None

    def _match_bb_range_file(
        self, directory: Path, effective_bb: int,
        vs_action: str | None = None,
    ) -> Path | None:
        """Find the file whose bb range covers effective_bb.

        For HU <25bb, also filters by vs_action ('raise' or 'limp').
        """
        candidates: list[tuple[Path, int, int]] = []

        for f in sorted(directory.iterdir()):
            if not f.is_file() or f.suffix != ".json" or f.name.startswith("_"):
                continue

            # Filter by vs_action if specified
            if vs_action:
                stem_lower = f.stem.lower()
                if vs_action.lower() == "raise" and "raise" not in stem_lower:
                    # Skip non-raise files (but keep files without action label)
                    if "limp" in stem_lower:
                        continue
                elif vs_action.lower() == "limp" and "limp" not in stem_lower:
                    if "raise" in stem_lower:
                        continue

            bb_range = _parse_bb_range_from_filename(f.stem)
            if bb_range:
                candidates.append((f, bb_range[0], bb_range[1]))

        if not candidates:
            # Fallback: first file
            return self._first_json(directory)

        # Find the range that covers effective_bb
        for fpath, lo, hi in candidates:
            if lo <= effective_bb <= hi:
                return fpath

        # No exact match — pick the closest
        candidates.sort(key=lambda t: abs(t[1] - effective_bb))
        return candidates[0][0]

    @staticmethod
    def _first_json(directory: Path) -> Path | None:
        """Return the first non-legend JSON file in a directory."""
        for f in sorted(directory.iterdir()):
            if f.is_file() and f.suffix == ".json" and not f.name.startswith("_"):
                return f
        return None

    # --- Hand extraction -----------------------------------------------------

    def _extract_hands(
        self, json_path: Path, filter_action: str | None,
    ) -> list[str]:
        """Load a JSON file and return the hand list, optionally filtered."""
        data = self._load_json(json_path)
        if data is None:
            return []
        if filter_action:
            return self._filter_by_action(data, filter_action)
        included = data.get("included_hands")
        if included:
            return list(included)
        all_hands = data.get("all_hands", {})
        return [h for h, color in all_hands.items() if color is not None]

    def _extract_hands_weighted(
        self, json_path: Path, filter_action: str | None,
    ) -> dict[str, float]:
        """Load a JSON file and return {hand: weight} (0.0-1.0).

        For single-color hands the weight is 1.0.
        For mixed hands like [{"color":"grey","weight":50},{"color":"red","weight":50}],
        the weight is the sum of matching-color weights / 100.
        For single-color-with-weight like {"color":"amber","weight":50},
        the weight is weight/100.
        """
        data = self._load_json(json_path)
        if data is None:
            return {}

        if not filter_action:
            included = data.get("included_hands")
            if included:
                return {h: 1.0 for h in included}
            all_hands = data.get("all_hands", {})
            return {h: 1.0 for h, c in all_hands.items() if c is not None}

        color_legend = data.get("color_legend", {})
        all_hands = data.get("all_hands", {})
        matching_colors = self._get_matching_colors(color_legend, filter_action)

        result: dict[str, float] = {}
        for hand, value in all_hands.items():
            if value is None:
                continue
            if isinstance(value, str):
                # Single color, full weight
                if value in matching_colors:
                    result[hand] = 1.0
            elif isinstance(value, list):
                # Mixed: [{"color":"grey","weight":50}, {"color":"red","weight":50}]
                total_w = sum(
                    e.get("weight", 0)
                    for e in value
                    if isinstance(e, dict) and e.get("color") in matching_colors
                )
                if total_w > 0:
                    result[hand] = min(total_w / 100.0, 1.0)
            elif isinstance(value, dict):
                # Single color + weight: {"color":"amber","weight":50}
                if value.get("color") in matching_colors:
                    result[hand] = min(value.get("weight", 100) / 100.0, 1.0)
        return result

    @staticmethod
    def _get_matching_colors(
        color_legend: dict[str, str], action: str,
    ) -> set[str]:
        """Return the set of color keys whose legend matches the action.

        action="call"       → legend starts with "call"/"flat"/"defend"
                               e.g. "Call 3bet", "Call / Fold vs Squeeze",
                               "Flat", "Defend".  Excludes "3B / Call 4B"
                               (which starts with "3b" → raise).
        action="raise"      → legend starts with "3b"/"jam"/"raise"/"all"
        action="open"       → SB openraising: raise/push hands only (NOT limp)
        action="limp"       → SB openraising: limp-first hands only
        action="iso_raise"  → BB defending: any non-check action
        """
        matching: set[str] = set()
        for color, legend_text in color_legend.items():
            legend_lower = legend_text.lower()
            if action == "call":
                if legend_lower.startswith(("call", "flat", "defend")):
                    matching.add(color)
            elif action == "raise":
                if legend_lower.startswith(("3b", "jam", "raise", "all")):
                    matching.add(color)
            elif action == "open":
                # SB openraising: raise/push/all-in hands, NOT limp
                if legend_lower.startswith("limp"):
                    continue
                if ("raise" in legend_lower or "open" in legend_lower
                        or legend_lower.startswith("all")
                        or "push" in legend_lower
                        or "jam" in legend_lower
                        or legend_lower.startswith("3x")):
                    matching.add(color)
            elif action == "limp":
                if legend_lower.startswith("limp"):
                    matching.add(color)
            elif action == "iso_raise":
                if not legend_lower.startswith("check"):
                    matching.add(color)
        return matching

    @staticmethod
    def _filter_by_action(data: dict, action: str) -> list[str]:
        """Filter hands by color_legend action type."""
        color_legend = data.get("color_legend", {})
        color_groups = data.get("color_groups", {})
        matching_colors = RangeManager._get_matching_colors(color_legend, action)

        result: list[str] = []
        for color in matching_colors:
            result.extend(color_groups.get(color, []))
        return result

    # --- JSON loading (cached) -----------------------------------------------

    def _load_json(self, path: Path) -> dict | None:
        key = str(path)
        if key in self._file_cache:
            return self._file_cache[key]
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._file_cache[key] = data
            return data
        except Exception:
            logger.exception("Failed to load range file: %s", path)
            self._file_cache[key] = None  # type: ignore[assignment]
            return None

    # --- Range metadata ------------------------------------------------------

    def get_range_with_colors(
        self,
        position: str,
        effective_bb: int = 100,
        category: str = "openraising",
        vs_position: str | None = None,
    ) -> dict[str, str | None]:
        """Return the full all_hands dict {hand: color_or_null}."""
        stack_dir = self._find_stack_dir(category, effective_bb)
        if stack_dir is None:
            return {}
        rye_pos = _POS_ENGINE_TO_RYE.get(position, position)
        json_path = self._find_matchup_file(stack_dir, rye_pos,
                                             _POS_ENGINE_TO_RYE.get(vs_position, vs_position)
                                             if vs_position else None)
        if json_path is None:
            json_path = self._find_file_by_position(stack_dir, rye_pos)
        if json_path is None:
            return {}
        data = self._load_json(json_path)
        if data is None:
            return {}
        return dict(data.get("all_hands", {}))

    # --- Combo expansion -----------------------------------------------------

    @staticmethod
    def expand_to_combos(
        hands: list[str],
        dead_cards: set[Card] | frozenset[Card] | None = None,
    ) -> list[tuple[Card, Card]]:
        """Expand canonical hand notation to concrete two-card combos.

        "AA"  → C(4,2)=6 combos (pair)
        "AKs" → 4 combos (suited)
        "AKo" → 12 combos (offsuit)

        Dead cards (bot's hole cards + community) are excluded.
        """
        dead = set(dead_cards) if dead_cards else set()
        result: list[tuple[Card, Card]] = []

        for hand in hands:
            hi, lo, htype = _parse_hand_notation(hand)

            if htype == "pair":
                cards = [Card(hi, s) for s in _ALL_SUITS if Card(hi, s) not in dead]
                for c1, c2 in combinations(cards, 2):
                    result.append((c1, c2))
            elif htype == "suited":
                for s in _ALL_SUITS:
                    c1 = Card(hi, s)
                    c2 = Card(lo, s)
                    if c1 not in dead and c2 not in dead:
                        result.append((c1, c2))
            else:  # offsuit
                for s1 in _ALL_SUITS:
                    for s2 in _ALL_SUITS:
                        if s1 == s2:
                            continue
                        c1 = Card(hi, s1)
                        c2 = Card(lo, s2)
                        if c1 not in dead and c2 not in dead:
                            result.append((c1, c2))

        return result

    # --- Category inference (for postflop opponent range) --------------------

    @staticmethod
    def infer_category(
        opp_position: str,
        preflop_actions: list[tuple[str, str]],
    ) -> str:
        """Infer the RYE range category from preflop action history."""
        raises = [a for a in preflop_actions if a[1] in ("raise", "allin")]

        if not raises:
            return "openraising"
        if len(raises) == 1:
            if raises[0][0] == opp_position:
                return "openraising"
            return "flatting"
        if len(raises) == 2:
            if raises[1][0] == opp_position:
                return "3betting"
            return "rejamming"
        if len(raises) >= 3:
            return "4bet"
        return "openraising"

    # --- Available stack tiers (for inspection) ------------------------------

    def get_available_stacks(self, category: str) -> list[int]:
        """Return sorted list of available bb tiers for a category."""
        key = category.lower().replace(" ", "_").replace("-", "_")
        key = _CATEGORY_ALIASES.get(key, key)
        tiers = self._stack_tiers.get(key, [])
        return sorted([bb for bb, _ in tiers], reverse=True)
