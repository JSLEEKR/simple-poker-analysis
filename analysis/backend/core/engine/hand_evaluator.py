"""Hand evaluation for Texas Holdem.

Evaluates 5-7 cards and returns the best 5-card poker hand.
No external poker libraries -- pure Python with itertools.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import IntEnum
from itertools import combinations

from backend.core.engine.deck import Card


class HandRank(IntEnum):
    """Poker hand rankings from lowest (1) to highest (10)."""

    HIGH_CARD = 1
    PAIR = 2
    TWO_PAIR = 3
    THREE_OF_A_KIND = 4
    STRAIGHT = 5
    FLUSH = 6
    FULL_HOUSE = 7
    FOUR_OF_A_KIND = 8
    STRAIGHT_FLUSH = 9
    ROYAL_FLUSH = 10


_HAND_NAMES = {
    HandRank.HIGH_CARD: "High Card",
    HandRank.PAIR: "Pair",
    HandRank.TWO_PAIR: "Two Pair",
    HandRank.THREE_OF_A_KIND: "Three of a Kind",
    HandRank.STRAIGHT: "Straight",
    HandRank.FLUSH: "Flush",
    HandRank.FULL_HOUSE: "Full House",
    HandRank.FOUR_OF_A_KIND: "Four of a Kind",
    HandRank.STRAIGHT_FLUSH: "Straight Flush",
    HandRank.ROYAL_FLUSH: "Royal Flush",
}


@dataclass(frozen=True)
class HandResult:
    """Result of evaluating a poker hand."""

    rank: HandRank
    name: str
    best_five: tuple
    tiebreak_values: tuple


def _is_flush(cards: tuple) -> bool:
    """Check if all 5 cards share the same suit."""
    return len({c.suit for c in cards}) == 1


def _straight_high(ranks: list[int]) -> int | None:
    """Return the high card of a straight, or None."""
    unique = sorted(set(ranks), reverse=True)
    if len(unique) != 5:
        return None
    if unique[0] - unique[4] == 4:
        return unique[0]
    if set(unique) == {14, 2, 3, 4, 5}:
        return 5
    return None


def _sort_straight(cards: tuple, high: int) -> tuple:
    """Sort cards for a straight display, handling wheel."""
    if high == 5:
        def sort_key(c):
            return 1 if c.rank == 14 else c.rank
        return tuple(sorted(cards, key=sort_key, reverse=True))
    return tuple(sorted(cards, key=lambda c: c.rank, reverse=True))


def _evaluate_five(cards: tuple) -> HandResult:
    """Evaluate exactly 5 cards and return a HandResult."""
    assert len(cards) == 5

    ranks = [c.rank for c in cards]
    rank_counts = Counter(ranks)
    flush = _is_flush(cards)
    straight_high = _straight_high(ranks)
    is_straight = straight_high is not None

    groups = sorted(rank_counts.items(), key=lambda x: (x[1], x[0]), reverse=True)

    if flush and is_straight:
        if straight_high == 14:
            return HandResult(
                rank=HandRank.ROYAL_FLUSH,
                name=_HAND_NAMES[HandRank.ROYAL_FLUSH],
                best_five=tuple(sorted(cards, key=lambda c: c.rank, reverse=True)),
                tiebreak_values=(14,),
            )
        return HandResult(
            rank=HandRank.STRAIGHT_FLUSH,
            name=_HAND_NAMES[HandRank.STRAIGHT_FLUSH],
            best_five=_sort_straight(cards, straight_high),
            tiebreak_values=(straight_high,),
        )

    if groups[0][1] == 4:
        quad_rank = groups[0][0]
        kicker = groups[1][0]
        sorted_cards = tuple(
            sorted(cards, key=lambda c: (c.rank == quad_rank, c.rank), reverse=True)
        )
        return HandResult(
            rank=HandRank.FOUR_OF_A_KIND,
            name=_HAND_NAMES[HandRank.FOUR_OF_A_KIND],
            best_five=sorted_cards,
            tiebreak_values=(quad_rank, kicker),
        )

    if groups[0][1] == 3 and groups[1][1] == 2:
        trip_rank = groups[0][0]
        pair_rank = groups[1][0]
        sorted_cards = tuple(
            sorted(
                cards,
                key=lambda c: (c.rank == trip_rank, c.rank == pair_rank, c.rank),
                reverse=True,
            )
        )
        return HandResult(
            rank=HandRank.FULL_HOUSE,
            name=_HAND_NAMES[HandRank.FULL_HOUSE],
            best_five=sorted_cards,
            tiebreak_values=(trip_rank, pair_rank),
        )

    if flush:
        sorted_cards = tuple(sorted(cards, key=lambda c: c.rank, reverse=True))
        tiebreak = tuple(c.rank for c in sorted_cards)
        return HandResult(
            rank=HandRank.FLUSH,
            name=_HAND_NAMES[HandRank.FLUSH],
            best_five=sorted_cards,
            tiebreak_values=tiebreak,
        )

    if is_straight:
        return HandResult(
            rank=HandRank.STRAIGHT,
            name=_HAND_NAMES[HandRank.STRAIGHT],
            best_five=_sort_straight(cards, straight_high),
            tiebreak_values=(straight_high,),
        )

    if groups[0][1] == 3:
        trip_rank = groups[0][0]
        kickers = sorted(
            [r for r, c in groups if c == 1], reverse=True
        )
        sorted_cards = tuple(
            sorted(
                cards,
                key=lambda c: (c.rank == trip_rank, c.rank),
                reverse=True,
            )
        )
        return HandResult(
            rank=HandRank.THREE_OF_A_KIND,
            name=_HAND_NAMES[HandRank.THREE_OF_A_KIND],
            best_five=sorted_cards,
            tiebreak_values=(trip_rank, *kickers),
        )

    if groups[0][1] == 2 and groups[1][1] == 2:
        pair_ranks = sorted([groups[0][0], groups[1][0]], reverse=True)
        kicker = groups[2][0]
        sorted_cards = tuple(
            sorted(
                cards,
                key=lambda c: (
                    c.rank == pair_ranks[0],
                    c.rank == pair_ranks[1],
                    c.rank,
                ),
                reverse=True,
            )
        )
        return HandResult(
            rank=HandRank.TWO_PAIR,
            name=_HAND_NAMES[HandRank.TWO_PAIR],
            best_five=sorted_cards,
            tiebreak_values=(pair_ranks[0], pair_ranks[1], kicker),
        )

    if groups[0][1] == 2:
        pair_rank = groups[0][0]
        kickers = sorted([r for r, c in groups if c == 1], reverse=True)
        sorted_cards = tuple(
            sorted(
                cards,
                key=lambda c: (c.rank == pair_rank, c.rank),
                reverse=True,
            )
        )
        return HandResult(
            rank=HandRank.PAIR,
            name=_HAND_NAMES[HandRank.PAIR],
            best_five=sorted_cards,
            tiebreak_values=(pair_rank, *kickers),
        )

    sorted_cards = tuple(sorted(cards, key=lambda c: c.rank, reverse=True))
    tiebreak = tuple(c.rank for c in sorted_cards)
    return HandResult(
        rank=HandRank.HIGH_CARD,
        name=_HAND_NAMES[HandRank.HIGH_CARD],
        best_five=sorted_cards,
        tiebreak_values=tiebreak,
    )


def evaluate_hand(cards: list[Card]) -> HandResult:
    """Evaluate 5-7 cards and return the best 5-card hand.

    Checks all C(n, 5) combinations and returns the highest-ranking one.
    """
    n = len(cards)
    if n < 5 or n > 7:
        raise ValueError(f"Expected 5-7 cards, got {n}")

    best: HandResult | None = None
    for combo in combinations(cards, 5):
        result = _evaluate_five(combo)
        if best is None or _result_gt(result, best):
            best = result

    assert best is not None
    return best


def _result_gt(a: HandResult, b: HandResult) -> bool:
    """Return True if hand a is strictly better than hand b."""
    if a.rank != b.rank:
        return a.rank > b.rank
    return a.tiebreak_values > b.tiebreak_values


def compare_hands(a: HandResult, b: HandResult) -> int:
    """Compare two HandResults.

    Returns:
        1 if a wins, -1 if b wins, 0 if split pot.
    """
    if a.rank != b.rank:
        return 1 if a.rank > b.rank else -1
    if a.tiebreak_values > b.tiebreak_values:
        return 1
    if a.tiebreak_values < b.tiebreak_values:
        return -1
    return 0


# ---------------------------------------------------------------------------
# Fast integer-only hand evaluation (for solver / MC — no object allocation)
# ---------------------------------------------------------------------------

# Tiebreaker encoding: base-15 packing (ranks 2-14 fit in one digit).
# category * _TB_MULT + packed_tiebreak ensures different categories never overlap.
_TB_BASE = 15
_TB_MULT = _TB_BASE ** 5  # 759375


def _pack_tb(values: tuple) -> int:
    """Pack up to 5 tiebreak values into a single integer (base-15)."""
    result = 0
    for v in values:
        result = result * _TB_BASE + v
    # Pad to 5 digits if fewer values
    for _ in range(5 - len(values)):
        result = result * _TB_BASE
    return result


def _fast_eval_five(c0_rank: int, c1_rank: int, c2_rank: int,
                    c3_rank: int, c4_rank: int, is_flush: bool) -> int:
    """Evaluate exactly 5 cards given ranks and flush flag. Returns int rank.

    Higher return value = better hand.  Uses direct array counting
    instead of Counter/sorted for speed.
    """
    # Count ranks using array (indices 0-14, we use 2-14)
    counts = [0] * 15
    counts[c0_rank] += 1
    counts[c1_rank] += 1
    counts[c2_rank] += 1
    counts[c3_rank] += 1
    counts[c4_rank] += 1

    # Build groups: (count, rank) sorted desc by count then rank
    # Scan from rank 14 down to 2 to naturally get highest-rank-first
    quads_rank = 0
    trips_rank = 0
    pairs: list[int] = []
    kickers: list[int] = []

    for r in range(14, 1, -1):
        c = counts[r]
        if c == 4:
            quads_rank = r
        elif c == 3:
            trips_rank = r
        elif c == 2:
            pairs.append(r)
        elif c == 1:
            kickers.append(r)

    # Straight detection
    # Find 5 consecutive ranks among the unique ranks present
    straight_high = 0
    unique_count = sum(1 for r in range(2, 15) if counts[r] > 0)
    if unique_count == 5:
        # Find min and max rank
        min_r = 0
        max_r = 0
        for r in range(2, 15):
            if counts[r] > 0:
                if min_r == 0:
                    min_r = r
                max_r = r
        if max_r - min_r == 4:
            straight_high = max_r
        # Check wheel: A-2-3-4-5
        elif counts[14] > 0 and counts[2] > 0 and counts[3] > 0 and counts[4] > 0 and counts[5] > 0:
            straight_high = 5

    # Classify hand
    if is_flush and straight_high > 0:
        if straight_high == 14:
            return 10 * _TB_MULT + _pack_tb((14,))  # Royal Flush
        return 9 * _TB_MULT + _pack_tb((straight_high,))  # Straight Flush

    if quads_rank > 0:
        kicker = kickers[0] if kickers else (pairs[0] if pairs else 0)
        return 8 * _TB_MULT + _pack_tb((quads_rank, kicker))

    if trips_rank > 0 and len(pairs) >= 1:
        return 7 * _TB_MULT + _pack_tb((trips_rank, pairs[0]))  # Full House

    if is_flush:
        # All 5 ranks as tiebreak, sorted desc (kickers list is already desc)
        all_ranks = sorted(
            [c0_rank, c1_rank, c2_rank, c3_rank, c4_rank], reverse=True,
        )
        return 6 * _TB_MULT + _pack_tb(tuple(all_ranks))

    if straight_high > 0:
        return 5 * _TB_MULT + _pack_tb((straight_high,))

    if trips_rank > 0:
        return 4 * _TB_MULT + _pack_tb((trips_rank, kickers[0], kickers[1]))

    if len(pairs) >= 2:
        kicker = kickers[0] if kickers else 0
        return 3 * _TB_MULT + _pack_tb((pairs[0], pairs[1], kicker))

    if len(pairs) == 1:
        # Pair + 3 kickers
        k0 = kickers[0] if len(kickers) > 0 else 0
        k1 = kickers[1] if len(kickers) > 1 else 0
        k2 = kickers[2] if len(kickers) > 2 else 0
        return 2 * _TB_MULT + _pack_tb((pairs[0], k0, k1, k2))

    # High card — all 5 ranks sorted desc
    all_ranks = sorted(
        [c0_rank, c1_rank, c2_rank, c3_rank, c4_rank], reverse=True,
    )
    return 1 * _TB_MULT + _pack_tb(tuple(all_ranks))


def fast_hand_rank(cards: list[Card]) -> int:
    """Return integer rank for 5-7 cards. Higher = better. For comparison only.

    This is a fast alternative to evaluate_hand() that skips HandResult
    construction, name lookups, and best-five tuple sorting.
    """
    n = len(cards)
    if n < 5 or n > 7:
        raise ValueError(f"Expected 5-7 cards, got {n}")

    if n == 5:
        s0 = cards[0].suit
        is_flush = (cards[1].suit == s0 and cards[2].suit == s0
                    and cards[3].suit == s0 and cards[4].suit == s0)
        return _fast_eval_five(
            cards[0].rank, cards[1].rank, cards[2].rank,
            cards[3].rank, cards[4].rank, is_flush,
        )

    best = 0
    for combo in combinations(cards, 5):
        s0 = combo[0].suit
        is_flush = (combo[1].suit == s0 and combo[2].suit == s0
                    and combo[3].suit == s0 and combo[4].suit == s0)
        val = _fast_eval_five(
            combo[0].rank, combo[1].rank, combo[2].rank,
            combo[3].rank, combo[4].rank, is_flush,
        )
        if val > best:
            best = val
    return best
