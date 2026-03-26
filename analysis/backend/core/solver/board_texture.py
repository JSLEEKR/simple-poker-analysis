"""Board texture classification for pre-solve scenario bucketing.

Classifies community cards into texture categories based on:
- Height: high (A/K highest), mid (Q/J/T), low (9 or below)
- Flush draw: mono (3+ same suit), twotone (2 same suit), rainbow (all different)
- Pairing: paired (any rank appears 2+), unpaired
- Connectivity: conn (2+ sequential ranks), gap (1-gap sequence), dry (no connections)

Produces a string key like "high_twotone_unpaired_conn" for cache lookup.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.core.engine.deck import Card


def classify_board(community: list[Card] | tuple[Card, ...]) -> str:
    """Classify board texture into a category string.

    Args:
        community: 3-5 community cards.

    Returns:
        Texture key string, e.g. "high_twotone_unpaired_conn".
        Returns "unknown" if fewer than 3 cards.
    """
    if len(community) < 3:
        return "unknown"

    ranks = [c.rank for c in community]
    suits = [c.suit for c in community]

    height = _classify_height(ranks)
    flush = _classify_flush(suits)
    pairing = _classify_pairing(ranks)
    connectivity = _classify_connectivity(ranks)

    return f"{height}_{flush}_{pairing}_{connectivity}"


def _classify_height(ranks: list[int]) -> str:
    """Classify board height by the highest card rank."""
    top = max(ranks)
    if top >= 13:       # A(14) or K(13)
        return "high"
    elif top >= 10:     # Q(12), J(11), T(10)
        return "mid"
    else:               # 9 or below
        return "low"


def _classify_flush(suits: list) -> str:
    """Classify flush draw potential."""
    counts = Counter(suits)
    max_suited = max(counts.values())
    if max_suited >= 3:
        return "mono"
    elif max_suited == 2:
        return "twotone"
    else:
        return "rainbow"


def _classify_pairing(ranks: list[int]) -> str:
    """Classify whether the board is paired."""
    counts = Counter(ranks)
    if max(counts.values()) >= 2:
        return "paired"
    return "unpaired"


def _classify_connectivity(ranks: list[int]) -> str:
    """Classify how connected the board ranks are.

    conn: 2+ ranks that are sequential (differ by 1)
    gap: 2+ ranks that differ by 2 (one-gap)
    dry: no close connections
    """
    unique = sorted(set(ranks))
    if len(unique) < 2:
        return "dry"

    # Check for sequential pairs (differ by 1)
    has_sequential = False
    has_gap = False
    for i in range(len(unique) - 1):
        diff = unique[i + 1] - unique[i]
        if diff == 1:
            has_sequential = True
        elif diff == 2:
            has_gap = True

    # Also check wheel connectivity: A(14) connects to 2,3,4,5
    if 14 in unique:
        low_ranks = [r for r in unique if r <= 5]
        if low_ranks:
            if min(low_ranks) <= 2:
                has_sequential = True
            elif min(low_ranks) <= 3:
                has_gap = True

    if has_sequential:
        return "conn"
    elif has_gap:
        return "gap"
    else:
        return "dry"
