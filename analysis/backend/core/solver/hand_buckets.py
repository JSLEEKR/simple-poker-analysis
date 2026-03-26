"""Hand bucket classification for pre-solve scenario bucketing.

Classifies a hole card + board combination into 5 strength buckets
using board_hand_percentile (exact enumeration against all possible
opponent hands on the current board).

Buckets:
  4 = MONSTER (top 15%): sets+, top two pair, straights, flushes
  3 = STRONG  (15-35%): overpair, TPTK, strong draws
  2 = MEDIUM  (35-55%): middle pair, weak TP, gutshot
  1 = WEAK    (55-75%): bottom pair, backdoor draws
  0 = AIR     (bottom 25%): no pair, no draw
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from backend.core.bots.hand_strength import board_hand_percentile

if TYPE_CHECKING:
    from backend.core.engine.deck import Card

# Bucket thresholds (percentile boundaries)
_BUCKET_THRESHOLDS: list[tuple[int, float]] = [
    (4, 0.85),   # MONSTER: pct >= 0.85
    (3, 0.65),   # STRONG:  pct >= 0.65
    (2, 0.45),   # MEDIUM:  pct >= 0.45
    (1, 0.25),   # WEAK:    pct >= 0.25
    # 0 = AIR:   pct < 0.25
]

BUCKET_NAMES: dict[int, str] = {
    4: "MONSTER",
    3: "STRONG",
    2: "MEDIUM",
    1: "WEAK",
    0: "AIR",
}


def classify_hand(
    hole: tuple[Card, Card],
    community: list[Card] | tuple[Card, ...],
) -> int:
    """Classify hand strength into a bucket (0-4).

    Uses board_hand_percentile for exact enumeration against all
    possible opponent hands on the current board.

    Args:
        hole: Player's two hole cards.
        community: 3-5 community cards.

    Returns:
        Integer bucket 0 (AIR) to 4 (MONSTER).
    """
    pct = board_hand_percentile(hole, tuple(community))

    for bucket, threshold in _BUCKET_THRESHOLDS:
        if pct >= threshold:
            return bucket
    return 0
