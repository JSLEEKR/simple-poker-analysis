"""Lightweight abstract heads-up poker game model for CFR training.

This is NOT the real game engine — it's a simplified model designed
for fast CFR iteration. Key simplifications:
- 2 players only (heads-up)
- Discrete bet abstractions (fold, check, call, r0.5, r1.0, r2.0, allin)
- Card abstraction via buckets (not real cards)
- Max 4 raises per street
- All 5 community cards are pre-dealt at hand start (external sampling)
- All hand buckets are pre-computed at deal time (no MC during traversal)
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from enum import IntEnum
from itertools import combinations

from backend.core.engine.deck import Card, Deck, Suit
from backend.core.engine.hand_evaluator import compare_hands, evaluate_hand


class AbstractAction(IntEnum):
    """Discrete abstract actions for CFR."""

    FOLD = 0
    CHECK = 1
    CALL = 2
    RAISE_POT = 3    # 1.0x pot
    ALLIN = 4


NUM_ACTIONS = len(AbstractAction)

# Action labels for info set keys
_ACTION_LABELS = {
    AbstractAction.FOLD: "f",
    AbstractAction.CHECK: "x",
    AbstractAction.CALL: "c",
    AbstractAction.RAISE_POT: "p",
    AbstractAction.ALLIN: "a",
}

MAX_RAISES_PER_STREET = 2

# Street names for info set encoding
_STREET_NAMES = ["preflop", "flop", "turn", "river"]

# Full deck for hand strength sampling
_ALL_CARDS: list[Card] = [Card(rank=r, suit=s) for s in Suit for r in range(2, 15)]

NUM_PREFLOP_BUCKETS = 8
NUM_POSTFLOP_BUCKETS = 10


# ---------------------------------------------------------------------------
# Fast preflop bucket lookup (no MC needed)
# ---------------------------------------------------------------------------

_PREFLOP_BUCKETS: dict[str, int] = {}


def _canonical_key(rank1: int, rank2: int, suited: bool) -> str:
    hi, lo = max(rank1, rank2), min(rank1, rank2)
    if hi == lo:
        return f"{hi}{lo}p"
    return f"{hi}{lo}{'s' if suited else 'o'}"


def _init_preflop_buckets() -> None:
    """Initialize preflop bucket table (169 canonical hands -> 0-7)."""
    pairs = {14:7,13:7,12:7,11:6,10:6,9:5,8:5,7:4,6:4,5:3,4:3,3:2,2:2}
    for r, b in pairs.items():
        _PREFLOP_BUCKETS[_canonical_key(r, r, False)] = b

    suited = {
        (14,13):7,(14,12):6,(14,11):5,(14,10):5,(14,9):4,(14,8):4,(14,7):3,
        (14,6):3,(14,5):3,(14,4):3,(14,3):3,(14,2):3,(13,12):5,(13,11):5,
        (13,10):4,(13,9):4,(13,8):3,(13,7):3,(13,6):3,(13,5):2,(13,4):2,
        (13,3):2,(13,2):2,(12,11):4,(12,10):4,(12,9):3,(12,8):3,(12,7):2,
        (12,6):2,(12,5):2,(12,4):2,(12,3):1,(12,2):1,(11,10):4,(11,9):3,
        (11,8):3,(11,7):2,(11,6):1,(11,5):1,(11,4):1,(11,3):1,(11,2):1,
        (10,9):3,(10,8):3,(10,7):2,(10,6):1,(10,5):1,(10,4):1,(10,3):1,
        (10,2):0,(9,8):3,(9,7):2,(9,6):1,(9,5):1,(9,4):1,(9,3):0,(9,2):0,
        (8,7):2,(8,6):1,(8,5):1,(8,4):0,(8,3):0,(8,2):0,(7,6):2,(7,5):1,
        (7,4):1,(7,3):0,(7,2):0,(6,5):1,(6,4):1,(6,3):0,(6,2):0,(5,4):1,
        (5,3):1,(5,2):0,(4,3):1,(4,2):0,(3,2):0,
    }
    for (h, l), b in suited.items():
        _PREFLOP_BUCKETS[_canonical_key(h, l, True)] = b

    offsuit = {
        (14,13):6,(14,12):5,(14,11):4,(14,10):4,(14,9):3,(14,8):3,(14,7):2,
        (14,6):2,(14,5):2,(14,4):2,(14,3):2,(14,2):2,(13,12):4,(13,11):4,
        (13,10):3,(13,9):3,(13,8):2,(13,7):2,(13,6):2,(13,5):1,(13,4):1,
        (13,3):1,(13,2):1,(12,11):3,(12,10):3,(12,9):2,(12,8):2,(12,7):1,
        (12,6):1,(12,5):1,(12,4):1,(12,3):1,(12,2):0,(11,10):3,(11,9):2,
        (11,8):2,(11,7):1,(11,6):1,(11,5):0,(11,4):0,(11,3):0,(11,2):0,
        (10,9):2,(10,8):2,(10,7):1,(10,6):1,(10,5):0,(10,4):0,(10,3):0,
        (10,2):0,(9,8):2,(9,7):1,(9,6):1,(9,5):0,(9,4):0,(9,3):0,(9,2):0,
        (8,7):1,(8,6):1,(8,5):0,(8,4):0,(8,3):0,(8,2):0,(7,6):1,(7,5):1,
        (7,4):0,(7,3):0,(7,2):0,(6,5):1,(6,4):0,(6,3):0,(6,2):0,(5,4):1,
        (5,3):0,(5,2):0,(4,3):0,(4,2):0,(3,2):0,
    }
    for (h, l), b in offsuit.items():
        _PREFLOP_BUCKETS[_canonical_key(h, l, False)] = b


_init_preflop_buckets()


def _fast_preflop_bucket(c1: Card, c2: Card) -> int:
    """O(1) preflop bucket lookup."""
    return _PREFLOP_BUCKETS.get(_canonical_key(c1.rank, c2.rank, c1.suit == c2.suit), 0)


def _fast_postflop_bucket(
    hole: tuple[Card, Card],
    board: tuple[Card, ...],
    num_buckets: int = NUM_POSTFLOP_BUCKETS,
    num_sims: int = 0,  # unused, kept for signature compat
) -> int:
    """Fast deterministic postflop bucket using hand rank + kicker strength.

    Instead of slow MC simulation, we:
    1. Evaluate actual hand rank (1-10)
    2. Use tiebreak values for sub-ranking within rank
    3. Map to bucket 0-9

    This is O(C(n,5)) = O(21) for 7 cards, no random sampling needed.
    """
    cards = list(hole) + list(board)
    if len(cards) < 5:
        return num_buckets // 2  # Incomplete board — middle bucket

    result = evaluate_hand(cards)
    rank = int(result.rank)  # 1-10

    # Map hand rank to approximate strength [0, 1]
    # High Card=0.1, Pair=0.25, TwoPair=0.4, Trips=0.55,
    # Straight=0.65, Flush=0.7, FullHouse=0.8, Quads=0.9,
    # StraightFlush=0.95, RoyalFlush=1.0
    _RANK_STRENGTH = {
        1: 0.10,  # High Card
        2: 0.25,  # Pair
        3: 0.42,  # Two Pair
        4: 0.55,  # Three of a Kind
        5: 0.65,  # Straight
        6: 0.72,  # Flush
        7: 0.82,  # Full House
        8: 0.92,  # Four of a Kind
        9: 0.97,  # Straight Flush
        10: 1.00, # Royal Flush
    }

    base = _RANK_STRENGTH.get(rank, 0.1)

    # Fine-tune within rank using tiebreak (e.g., top pair vs bottom pair)
    # Tiebreak[0] is the primary kicker rank (2-14)
    if result.tiebreak_values:
        primary_kicker = result.tiebreak_values[0]
        # Normalize kicker contribution: (2-14) -> (0, 0.08)
        kicker_bonus = (primary_kicker - 2) / 12.0 * 0.08
        base = min(1.0, base + kicker_bonus)

    bucket = int(base * num_buckets)
    return min(bucket, num_buckets - 1)


# ---------------------------------------------------------------------------
# State and game logic
# ---------------------------------------------------------------------------

@dataclass
class AbstractState:
    """State of the abstract poker game during CFR traversal.

    All cards and buckets are pre-computed at hand creation for speed.
    """

    stacks: list[int]
    pot: int
    bets: list[int]

    # Pre-computed buckets: [player][street] -> bucket
    # street 0=preflop, 1=flop, 2=turn, 3=river
    buckets: list[list[int]]

    # Cards for showdown evaluation
    hole_cards: list[tuple[Card, Card]]
    all_board: tuple[Card, ...]

    # Game flow
    board_dealt: int
    street: int
    action_history: list[list[str]]
    raises_this_street: int
    current_player: int
    is_terminal: bool
    winner: int  # -1=active, 0/1=fold winner, -2=showdown


def new_hand(stack: int = 200, sb: int = 1, bb: int = 2) -> AbstractState:
    """Deal a new hand with all cards and buckets pre-computed."""
    deck = Deck()
    deck.shuffle()

    p0_cards = tuple(deck.deal(2))
    p1_cards = tuple(deck.deal(2))
    flop = tuple(deck.deal(3))
    turn = tuple(deck.deal(1))
    river = tuple(deck.deal(1))
    all_board = flop + turn + river

    # Pre-compute all buckets for both players at all streets
    buckets = [
        [0, 0, 0, 0],  # player 0
        [0, 0, 0, 0],  # player 1
    ]
    for p, hole in enumerate([p0_cards, p1_cards]):
        buckets[p][0] = _fast_preflop_bucket(hole[0], hole[1])
        buckets[p][1] = _fast_postflop_bucket(hole, flop)
        buckets[p][2] = _fast_postflop_bucket(hole, flop + turn)
        buckets[p][3] = _fast_postflop_bucket(hole, all_board)

    effective_stack = stack * bb

    return AbstractState(
        stacks=[effective_stack - sb, effective_stack - bb],
        pot=sb + bb,
        bets=[sb, bb],
        buckets=buckets,
        hole_cards=[p0_cards, p1_cards],
        all_board=all_board,
        board_dealt=0,
        street=0,
        action_history=[[]],
        raises_this_street=0,
        current_player=0,
        is_terminal=False,
        winner=-1,
    )


def get_info_set_key(state: AbstractState, player: int) -> str:
    """Build info set key — O(1) bucket lookup (pre-computed)."""
    bucket = state.buckets[player][state.street]
    street_name = _STREET_NAMES[state.street]

    # Flatten action history into compact string
    parts = []
    for sa in state.action_history:
        parts.append("".join(sa))
    history = "|".join(parts)

    return f"{player}|{bucket}|{street_name}|{history}"


def get_valid_actions(state: AbstractState) -> list[AbstractAction]:
    """Return valid abstract actions for current player."""
    if state.is_terminal:
        return []

    p = state.current_player
    opp = 1 - p
    actions: list[AbstractAction] = []

    to_call = state.bets[opp] - state.bets[p]

    if to_call > 0:
        actions.append(AbstractAction.FOLD)
        if state.stacks[p] > 0:
            actions.append(AbstractAction.CALL)
    else:
        actions.append(AbstractAction.CHECK)

    if state.raises_this_street < MAX_RAISES_PER_STREET and state.stacks[p] > max(0, to_call):
        remaining = state.stacks[p] - max(0, to_call)
        if remaining > 0:
            actions.append(AbstractAction.RAISE_POT)

    if state.stacks[p] > 0:
        actions.append(AbstractAction.ALLIN)

    return actions


def apply_action(state: AbstractState, action: AbstractAction) -> AbstractState:
    """Apply action (mutates state in-place for speed)."""
    p = state.current_player
    opp = 1 - p
    to_call = max(0, state.bets[opp] - state.bets[p])
    pot = state.pot

    state.action_history[state.street].append(_ACTION_LABELS[action])

    if action == AbstractAction.FOLD:
        state.is_terminal = True
        state.winner = opp
        return state

    if action == AbstractAction.CHECK:
        sa = state.action_history[state.street]
        if len(sa) >= 2 and sa[-1] == "x" and sa[-2] == "x":
            return _advance_street(state)
        state.current_player = opp
        return state

    if action == AbstractAction.CALL:
        actual = min(to_call, state.stacks[p])
        state.stacks[p] -= actual
        state.bets[p] += actual
        state.pot += actual
        if state.street == 0 and len(state.action_history[0]) == 1:
            state.current_player = opp
            return state
        return _advance_street(state)

    # Raises
    if action == AbstractAction.RAISE_POT:
        raise_chips = max(1, pot)
    else:  # ALLIN
        raise_chips = state.stacks[p]

    actual = min(to_call + raise_chips, state.stacks[p])
    state.stacks[p] -= actual
    state.bets[p] += actual
    state.pot += actual
    state.raises_this_street += 1

    if state.stacks[opp] == 0:
        return _advance_street(state)

    state.current_player = opp
    return state


def _advance_street(state: AbstractState) -> AbstractState:
    """Move to next street or showdown."""
    state.bets = [0, 0]
    state.raises_this_street = 0

    if state.stacks[0] == 0 or state.stacks[1] == 0:
        state.board_dealt = 5
        state.street = 3
        state.is_terminal = True
        state.winner = -2
        return state

    if state.street >= 3:
        state.is_terminal = True
        state.winner = -2
        return state

    state.street += 1
    state.board_dealt = [0, 3, 4, 5][state.street]
    state.action_history.append([])
    state.current_player = 1  # OOP first postflop
    return state


def get_terminal_value(state: AbstractState, player: int) -> float:
    """Get payoff for a terminal state."""
    if state.winner == -2:
        # Showdown
        hole0 = list(state.hole_cards[0])
        hole1 = list(state.hole_cards[1])
        board = list(state.all_board)
        hand0 = evaluate_hand(hole0 + board)
        hand1 = evaluate_hand(hole1 + board)
        cmp = compare_hands(hand0, hand1)
        half = state.pot / 2.0
        if cmp > 0:
            return half if player == 0 else -half
        elif cmp < 0:
            return -half if player == 0 else half
        return 0.0

    # Fold
    if state.winner == player:
        return state.pot / 2.0
    return -state.pot / 2.0
