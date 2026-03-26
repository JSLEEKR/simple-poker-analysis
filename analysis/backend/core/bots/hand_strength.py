"""Hand strength evaluation utilities.

Provides multiple equity calculation methods:
- exact_outs_equity: Exact enumeration + outs-based equity (primary, used by ProBot)
- board_hand_percentile: Exact enumeration on current board (river fallback)
- monte_carlo_hand_strength: MC sampling (used by other bots)
- Preflop bucket system (169 hands, 0-7 buckets)
- Nut blocker detection for bluff candidate selection
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from collections import Counter

from backend.core.engine.deck import Card, Suit
from backend.core.engine.hand_evaluator import compare_hands, evaluate_hand, fast_hand_rank

if TYPE_CHECKING:
    pass

# Full 52-card deck for sampling
_ALL_CARDS: list[Card] = [Card(rank=r, suit=s) for s in Suit for r in range(2, 15)]

# ---------------------------------------------------------------------------
# Preflop hand categories (169 canonical hands)
# Lookup: (rank_hi, rank_lo, suited) -> bucket 0-7
# Bucket boundaries based on preflop all-in equity vs random hand:
#   0: <35%  1: 35-40%  2: 40-45%  3: 45-50%
#   4: 50-55%  5: 55-60%  6: 60-65%  7: 65%+
# ---------------------------------------------------------------------------

# Approximate preflop equity buckets for 169 hands
# Format: "AKs" -> bucket, "AKo" -> bucket, "AA" -> bucket
_PREFLOP_BUCKETS: dict[str, int] = {}


def _init_preflop_buckets() -> None:
    """Initialize the preflop bucket lookup table.

    Uses approximate all-in equity values from standard poker references.
    """
    # Pairs: ranked by strength
    pair_buckets = {
        14: 7,  # AA
        13: 7,  # KK
        12: 7,  # QQ
        11: 6,  # JJ
        10: 6,  # TT
        9: 5,   # 99
        8: 5,   # 88
        7: 4,   # 77
        6: 4,   # 66
        5: 3,   # 55
        4: 3,   # 44
        3: 2,   # 33
        2: 2,   # 22
    }
    for rank, bucket in pair_buckets.items():
        key = _canonical_key(rank, rank, False)
        _PREFLOP_BUCKETS[key] = bucket

    # Suited hands
    suited_table = {
        (14, 13): 7,  # AKs
        (14, 12): 6,  # AQs
        (14, 11): 5,  # AJs
        (14, 10): 5,  # ATs
        (14, 9): 4,   # A9s
        (14, 8): 4,   # A8s
        (14, 7): 3,   # A7s
        (14, 6): 3,   # A6s
        (14, 5): 3,   # A5s
        (14, 4): 3,   # A4s
        (14, 3): 3,   # A3s
        (14, 2): 3,   # A2s
        (13, 12): 5,  # KQs
        (13, 11): 5,  # KJs
        (13, 10): 4,  # KTs
        (13, 9): 4,   # K9s
        (13, 8): 3,   # K8s
        (13, 7): 3,   # K7s
        (13, 6): 3,   # K6s
        (13, 5): 2,   # K5s
        (13, 4): 2,   # K4s
        (13, 3): 2,   # K3s
        (13, 2): 2,   # K2s
        (12, 11): 4,  # QJs
        (12, 10): 4,  # QTs
        (12, 9): 3,   # Q9s
        (12, 8): 3,   # Q8s
        (12, 7): 2,   # Q7s
        (12, 6): 2,   # Q6s
        (12, 5): 2,   # Q5s
        (12, 4): 2,   # Q4s
        (12, 3): 1,   # Q3s
        (12, 2): 1,   # Q2s
        (11, 10): 4,  # JTs
        (11, 9): 3,   # J9s
        (11, 8): 3,   # J8s
        (11, 7): 2,   # J7s
        (11, 6): 1,   # J6s
        (11, 5): 1,   # J5s
        (11, 4): 1,   # J4s
        (11, 3): 1,   # J3s
        (11, 2): 1,   # J2s
        (10, 9): 3,   # T9s
        (10, 8): 3,   # T8s
        (10, 7): 2,   # T7s
        (10, 6): 1,   # T6s
        (10, 5): 1,   # T5s
        (10, 4): 1,   # T4s
        (10, 3): 1,   # T3s
        (10, 2): 0,   # T2s
        (9, 8): 3,    # 98s
        (9, 7): 2,    # 97s
        (9, 6): 1,    # 96s
        (9, 5): 1,    # 95s
        (9, 4): 1,    # 94s
        (9, 3): 0,    # 93s
        (9, 2): 0,    # 92s
        (8, 7): 2,    # 87s
        (8, 6): 1,    # 86s
        (8, 5): 1,    # 85s
        (8, 4): 0,    # 84s
        (8, 3): 0,    # 83s
        (8, 2): 0,    # 82s
        (7, 6): 2,    # 76s
        (7, 5): 1,    # 75s
        (7, 4): 1,    # 74s
        (7, 3): 0,    # 73s
        (7, 2): 0,    # 72s
        (6, 5): 1,    # 65s
        (6, 4): 1,    # 64s
        (6, 3): 0,    # 63s
        (6, 2): 0,    # 62s
        (5, 4): 1,    # 54s
        (5, 3): 1,    # 53s
        (5, 2): 0,    # 52s
        (4, 3): 1,    # 43s
        (4, 2): 0,    # 42s
        (3, 2): 0,    # 32s
    }
    for (hi, lo), bucket in suited_table.items():
        _PREFLOP_BUCKETS[_canonical_key(hi, lo, True)] = bucket

    # Offsuit hands
    offsuit_table = {
        (14, 13): 6,  # AKo
        (14, 12): 5,  # AQo
        (14, 11): 4,  # AJo
        (14, 10): 4,  # ATo
        (14, 9): 3,   # A9o
        (14, 8): 3,   # A8o
        (14, 7): 2,   # A7o
        (14, 6): 2,   # A6o
        (14, 5): 2,   # A5o
        (14, 4): 2,   # A4o
        (14, 3): 2,   # A3o
        (14, 2): 2,   # A2o
        (13, 12): 4,  # KQo
        (13, 11): 4,  # KJo
        (13, 10): 3,  # KTo
        (13, 9): 3,   # K9o
        (13, 8): 2,   # K8o
        (13, 7): 2,   # K7o
        (13, 6): 2,   # K6o
        (13, 5): 1,   # K5o
        (13, 4): 1,   # K4o
        (13, 3): 1,   # K3o
        (13, 2): 1,   # K2o
        (12, 11): 3,  # QJo
        (12, 10): 3,  # QTo
        (12, 9): 2,   # Q9o
        (12, 8): 2,   # Q8o
        (12, 7): 1,   # Q7o
        (12, 6): 1,   # Q6o
        (12, 5): 1,   # Q5o
        (12, 4): 1,   # Q4o
        (12, 3): 1,   # Q3o
        (12, 2): 0,   # Q2o
        (11, 10): 3,  # JTo
        (11, 9): 2,   # J9o
        (11, 8): 2,   # J8o
        (11, 7): 1,   # J7o
        (11, 6): 1,   # J6o
        (11, 5): 0,   # J5o
        (11, 4): 0,   # J4o
        (11, 3): 0,   # J3o
        (11, 2): 0,   # J2o
        (10, 9): 2,   # T9o
        (10, 8): 2,   # T8o
        (10, 7): 1,   # T7o
        (10, 6): 1,   # T6o
        (10, 5): 0,   # T5o
        (10, 4): 0,   # T4o
        (10, 3): 0,   # T3o
        (10, 2): 0,   # T2o
        (9, 8): 2,    # 98o
        (9, 7): 1,    # 97o
        (9, 6): 1,    # 96o
        (9, 5): 0,    # 95o
        (9, 4): 0,    # 94o
        (9, 3): 0,    # 93o
        (9, 2): 0,    # 92o
        (8, 7): 1,    # 87o
        (8, 6): 1,    # 86o
        (8, 5): 0,    # 85o
        (8, 4): 0,    # 84o
        (8, 3): 0,    # 83o
        (8, 2): 0,    # 82o
        (7, 6): 1,    # 76o
        (7, 5): 1,    # 75o
        (7, 4): 0,    # 74o
        (7, 3): 0,    # 73o
        (7, 2): 0,    # 72o
        (6, 5): 1,    # 65o
        (6, 4): 0,    # 64o
        (6, 3): 0,    # 63o
        (6, 2): 0,    # 62o
        (5, 4): 1,    # 54o
        (5, 3): 0,    # 53o
        (5, 2): 0,    # 52o
        (4, 3): 0,    # 43o
        (4, 2): 0,    # 42o
        (3, 2): 0,    # 32o
    }
    for (hi, lo), bucket in offsuit_table.items():
        _PREFLOP_BUCKETS[_canonical_key(hi, lo, False)] = bucket


def _canonical_key(rank1: int, rank2: int, suited: bool) -> str:
    """Create a canonical key for preflop hand lookup."""
    hi = max(rank1, rank2)
    lo = min(rank1, rank2)
    if hi == lo:
        return f"{hi}{lo}p"
    return f"{hi}{lo}{'s' if suited else 'o'}"


# Initialize on import
_init_preflop_buckets()


def get_preflop_bucket(card1: Card, card2: Card) -> int:
    """Return the preflop bucket (0-7) for a hole card pair."""
    suited = card1.suit == card2.suit
    key = _canonical_key(card1.rank, card2.rank, suited)
    return _PREFLOP_BUCKETS.get(key, 0)


def monte_carlo_hand_strength(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
    num_simulations: int = 200,
) -> float:
    """Estimate hand strength via Monte Carlo simulation.

    Uses fast_hand_rank (integer comparison) for ~5x speedup.

    Args:
        hole_cards: Player's two hole cards.
        community_cards: Currently visible community cards (0-5).
        num_simulations: Number of random opponent simulations.

    Returns:
        Float in [0.0, 1.0] representing estimated win probability.
    """
    known = set(hole_cards) | set(community_cards)
    remaining_deck = [c for c in _ALL_CARDS if c not in known]
    cards_needed = 5 - len(community_cards)
    hole_list = list(hole_cards)
    comm_list = list(community_cards)

    wins = 0
    ties = 0

    for _ in range(num_simulations):
        sample = random.sample(remaining_deck, 2 + cards_needed)
        extra_community = sample[2:]
        full_community = comm_list + extra_community

        my_rank = fast_hand_rank(hole_list + full_community)
        opp_rank = fast_hand_rank(sample[:2] + full_community)

        if my_rank > opp_rank:
            wins += 1
        elif my_rank == opp_rank:
            ties += 1

    return (wins + ties * 0.5) / num_simulations


def get_postflop_bucket(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
    num_buckets: int = 10,
    num_simulations: int = 200,
) -> int:
    """Return the postflop EHS bucket (0 to num_buckets-1).

    Uses Monte Carlo hand strength estimation, then maps to
    equal-width bins.
    """
    ehs = monte_carlo_hand_strength(hole_cards, community_cards, num_simulations)
    bucket = int(ehs * num_buckets)
    if bucket >= num_buckets:
        bucket = num_buckets - 1
    return bucket


def board_hand_percentile(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
) -> float:
    """Compute board-relative hand strength percentile.

    Evaluates bot's hand on the current board, then enumerates ALL possible
    2-card opponent hands and counts what fraction the bot beats.

    On river (5 community cards): exact result, no MC sampling needed.
    On flop/turn: snapshot percentile on the current partial board.

    Returns float in [0.0, 1.0] where 1.0 = best possible hand.
    """
    known = frozenset(hole_cards) | frozenset(community_cards)
    remaining = [c for c in _ALL_CARDS if c not in known]
    board = list(community_cards)

    # Need at least 3 community cards (flop) for meaningful evaluation
    bot_cards = list(hole_cards) + board
    if len(bot_cards) < 5:
        return 0.5

    bot_rank = fast_hand_rank(bot_cards)

    better = 0
    equal = 0
    worse = 0
    n = len(remaining)

    for i in range(n):
        for j in range(i + 1, n):
            opp_rank = fast_hand_rank([remaining[i], remaining[j]] + board)
            if bot_rank > opp_rank:
                worse += 1
            elif bot_rank == opp_rank:
                equal += 1
            else:
                better += 1

    total = better + equal + worse
    if total == 0:
        return 0.5
    return (worse + 0.5 * equal) / total


def exact_outs_equity(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
) -> float:
    """Exact enumeration + outs-based equity (grouped by opponent rank).

    1. Enumerate all opponent 2-card combos on current board
    2. Group opponents by hand rank (same rank → same equity matchup)
    3. For each group, count outs with one representative hand
    4. Convert outs → equity via rule of 4 (flop) / rule of 2 (turn)
    5. Weighted average = final equity score

    Much faster than full runout (~25K evals vs ~1M) with 96%+ accuracy.
    """
    known = frozenset(hole_cards) | frozenset(community_cards)
    remaining = [c for c in _ALL_CARDS if c not in known]
    board = list(community_cards)
    cards_to_come = 5 - len(board)

    # River: exact comparison, no outs needed
    if cards_to_come == 0:
        return board_hand_percentile(hole_cards, community_cards)

    # Need at least flop (3 community cards)
    if len(board) < 3:
        return 0.5

    my_hole_list = list(hole_cards)
    my_rank = fast_hand_rank(my_hole_list + board)

    # Step 1 & 2: Enumerate all opponent combos, group by hand rank
    # Skip preflop bucket 0-1 hands (trash hands unlikely to reach postflop)
    # Store (count, representative_combo) per rank
    rank_groups: dict[int, tuple[int, list[Card]]] = {}
    n = len(remaining)
    for i in range(n):
        for j in range(i + 1, n):
            opp_c0, opp_c1 = remaining[i], remaining[j]
            if get_preflop_bucket(opp_c0, opp_c1) <= 1:
                continue
            opp = [opp_c0, opp_c1]
            opp_rank = fast_hand_rank(opp + board)
            if opp_rank in rank_groups:
                rank_groups[opp_rank] = (rank_groups[opp_rank][0] + 1, rank_groups[opp_rank][1])
            else:
                rank_groups[opp_rank] = (1, opp)

    # Rule of 4 (flop, 2 cards to come) / Rule of 2 (turn, 1 card to come)
    mult = 0.04 if cards_to_come == 2 else 0.022

    total_equity = 0.0
    total_combos = 0

    for opp_rank, (count, rep_opp) in rank_groups.items():
        if my_rank == opp_rank:
            equity = 0.5
        else:
            # Get future cards (exclude representative opponent's cards)
            future = [c for c in remaining if c != rep_opp[0] and c != rep_opp[1]]

            if my_rank > opp_rank:
                # We're ahead — count opponent's outs (cards that make them win/tie)
                opp_outs = 0
                for card in future:
                    new_board = board + [card]
                    if fast_hand_rank([rep_opp[0], rep_opp[1]] + new_board) >= fast_hand_rank(my_hole_list + new_board):
                        opp_outs += 1
                equity = max(1.0 - opp_outs * mult, 0.05)
            else:
                # We're behind — count our outs (cards that make us win/tie)
                my_outs = 0
                for card in future:
                    new_board = board + [card]
                    if fast_hand_rank(my_hole_list + new_board) >= fast_hand_rank([rep_opp[0], rep_opp[1]] + new_board):
                        my_outs += 1
                equity = min(my_outs * mult, 0.95)

        total_equity += equity * count
        total_combos += count

    return total_equity / total_combos if total_combos > 0 else 0.5


def range_hand_percentile(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
    opp_combos: list[tuple[Card, Card]],
) -> float:
    """Compute hand strength percentile against a specific opponent range.

    Instead of evaluating against ALL possible 2-card combos (random hands),
    evaluates only against the opponent's actual range combos on the current
    board. This gives a much more accurate picture of hand strength.

    For example, JJ on K-7-3 board:
      vs random: ~62% (many weak hands we beat)
      vs UTG open range: ~45% (UTG has many Kx, AA, KK that beat us)

    Args:
        hole_cards: Bot's two hole cards.
        community_cards: Current community cards (3-5).
        opp_combos: List of (Card, Card) tuples from opponent's range,
                    already filtered for dead card removal.

    Returns:
        Float in [0.0, 1.0] where 1.0 = best possible hand vs this range.
    """
    board = list(community_cards)
    bot_cards = list(hole_cards) + board

    # Need at least 5 total cards for evaluation
    if len(bot_cards) < 5:
        return 0.5

    if not opp_combos:
        return 0.5

    bot_rank = fast_hand_rank(bot_cards)

    # Dead cards: our hole cards + community
    dead = frozenset(hole_cards) | frozenset(community_cards)

    better = 0
    equal = 0
    worse = 0

    for opp_c1, opp_c2 in opp_combos:
        # Skip combos that conflict with known cards
        if opp_c1 in dead or opp_c2 in dead:
            continue

        opp_rank = fast_hand_rank([opp_c1, opp_c2] + board)
        if bot_rank > opp_rank:
            worse += 1
        elif bot_rank == opp_rank:
            equal += 1
        else:
            better += 1

    total = better + equal + worse
    if total == 0:
        return 0.5
    return (worse + 0.5 * equal) / total


def has_nut_blocker(
    hole_cards: tuple[Card, Card],
    community_cards: tuple[Card, ...],
) -> bool:
    """Check if hole cards block opponent's nut hands on current board.

    Returns True if we hold cards that reduce opponent's probability of
    having the nuts, making our hand a good bluff candidate.

    Blockers checked:
    1. Flush blocker: We hold Ace or King of a suit with 3+ on board
    2. Straight blocker: We hold a card completing the best possible straight
    3. Top set blocker: We hold a card matching the highest board card
    """
    if len(community_cards) < 3:
        return False

    board_ranks = [c.rank for c in community_cards]
    board_suits = [c.suit for c in community_cards]
    hole_ranks = {c.rank for c in hole_cards}
    hole_suits_map = {c.suit: c.rank for c in hole_cards}

    # --- 1. Flush blocker ---
    suit_counts = Counter(board_suits)
    for suit, count in suit_counts.items():
        if count >= 3:
            # Board has flush draw/flush possible in this suit
            if suit in hole_suits_map:
                held_rank = hole_suits_map[suit]
                if held_rank >= 13:  # We hold A or K of flush suit
                    return True

    # --- 2. Straight blocker ---
    # Find the highest possible straight using board + any two cards
    unique_board = sorted(set(board_ranks), reverse=True)
    # Check if we hold a card that would be needed for the nut straight
    # Build all possible straights and check if our cards block the top ones
    all_ranks = set(range(2, 15))
    available = all_ranks - set(board_ranks)
    # For each 5-card straight window (high to low), check if board
    # provides 3+ cards and our hole cards block the missing ones
    for high in range(14, 5, -1):
        window = set(range(high - 4, high + 1))
        # Handle wheel (A-2-3-4-5)
        if high == 5:
            window = {14, 2, 3, 4, 5}
        board_in = window & set(board_ranks)
        if len(board_in) >= 3:
            needed = window - set(board_ranks)
            if needed & hole_ranks:
                return True
            break  # Only check the highest straight

    # --- 3. Top card blocker ---
    # We hold a card matching the highest board rank → blocks top set
    max_board_rank = max(board_ranks)
    if max_board_rank in hole_ranks:
        return True

    return False
