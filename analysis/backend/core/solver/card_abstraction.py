"""Card abstraction for CFR solver.

Maps concrete poker hands to abstract buckets to reduce the
information set space:
- Preflop: 169 canonical hands -> 8 buckets (equity-based)
- Postflop: EHS (Effective Hand Strength) -> 10 buckets per street
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from backend.core.engine.deck import Card, Suit
from backend.core.engine.hand_evaluator import compare_hands, evaluate_hand

if TYPE_CHECKING:
    pass

# Full 52-card deck for sampling
_ALL_CARDS: list[Card] = [Card(rank=r, suit=s) for s in Suit for r in range(2, 15)]

NUM_PREFLOP_BUCKETS = 8
NUM_POSTFLOP_BUCKETS = 10

# ---------------------------------------------------------------------------
# Preflop buckets: canonical hand -> bucket 0-7
# Imported from hand_strength module for consistency
# ---------------------------------------------------------------------------

from backend.core.bots.hand_strength import get_preflop_bucket  # noqa: E402


def preflop_bucket(card1: Card, card2: Card) -> int:
    """Return preflop bucket 0-7 for a hole card pair."""
    return get_preflop_bucket(card1, card2)


# ---------------------------------------------------------------------------
# Postflop buckets: EHS-based binning
# ---------------------------------------------------------------------------

def ehs(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
    num_simulations: int = 300,
) -> float:
    """Effective Hand Strength via Monte Carlo.

    Returns probability of winning against a random opponent hand [0, 1].
    """
    known = set(hole_cards) | set(community_cards)
    remaining = [c for c in _ALL_CARDS if c not in known]
    cards_needed = 5 - len(community_cards)

    wins = 0
    ties = 0

    for _ in range(num_simulations):
        sample = random.sample(remaining, 2 + cards_needed)
        opp = sample[:2]
        extra = sample[2:]

        full_board = list(community_cards) + extra
        my_hand = evaluate_hand(list(hole_cards) + full_board)
        opp_hand = evaluate_hand(list(opp) + full_board)

        cmp = compare_hands(my_hand, opp_hand)
        if cmp > 0:
            wins += 1
        elif cmp == 0:
            ties += 1

    return (wins + ties * 0.5) / num_simulations


def postflop_bucket(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
    num_buckets: int = NUM_POSTFLOP_BUCKETS,
    num_simulations: int = 300,
) -> int:
    """Map postflop hand to a bucket [0, num_buckets-1] using EHS."""
    strength = ehs(hole_cards, community_cards, num_simulations)
    bucket = int(strength * num_buckets)
    return min(bucket, num_buckets - 1)


def get_hand_bucket(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
) -> int:
    """Return the appropriate bucket for the current street.

    Preflop: 0-7
    Postflop: 0-9
    """
    if len(community_cards) == 0:
        return preflop_bucket(hole_cards[0], hole_cards[1])
    return postflop_bucket(hole_cards, community_cards)
