"""Draw and made-hand classification for postflop decision-making.

Classifies a hole card + board combination into:
- Made hands: set, two_pair, overpair, top_pair, mid_pair, low_pair, high_card
- Draws: flush draw, OESD, gutshot, backdoor FD, backdoor SD, overcards
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.core.engine.deck import Card


@dataclass
class HandClassification:
    """Complete hand + draw classification."""

    # Made hand (mutually exclusive, strongest wins)
    made_hand: str  # "set", "two_pair", "overpair", "top_pair",
    #                 "mid_pair", "low_pair", "high_card"

    # Draw flags (can be combined)
    has_flush_draw: bool = False      # 4 cards same suit (9 outs)
    has_backdoor_fd: bool = False     # 3 cards same suit (needs 2 runners)
    has_oesd: bool = False            # 4 consecutive ranks (8 outs)
    has_gutshot: bool = False         # 3-of-4 consecutive (4 outs)
    has_backdoor_sd: bool = False     # 3 cards within 4 ranks
    has_overcards: bool = False       # both hole cards above board

    @property
    def has_strong_draw(self) -> bool:
        return self.has_flush_draw or self.has_oesd

    @property
    def has_any_draw(self) -> bool:
        return (
            self.has_flush_draw or self.has_oesd or self.has_gutshot
            or self.has_backdoor_fd or self.has_backdoor_sd
        )

    @property
    def draw_count(self) -> int:
        """Number of active draw types (for combo draws)."""
        return sum([
            self.has_flush_draw, self.has_backdoor_fd,
            self.has_oesd, self.has_gutshot,
            self.has_backdoor_sd,
        ])


def classify_hand_draws(
    hole: tuple[Card, Card],
    community: list[Card] | tuple[Card, ...],
) -> HandClassification:
    """Classify hole cards + board into made hand and draw categories.

    Args:
        hole: Player's two hole cards.
        community: 3-5 community cards.

    Returns:
        HandClassification with made hand type and draw flags.
    """
    hole_ranks = [c.rank for c in hole]
    hole_suits = [c.suit for c in hole]
    board_ranks = [c.rank for c in community]
    board_suits = [c.suit for c in community]

    all_ranks = hole_ranks + board_ranks
    all_suits = hole_suits + board_suits

    made = _classify_made(hole_ranks, board_ranks)
    fd, bfd = _detect_flush_draws(hole_suits, board_suits)
    oesd, gut, bsd = _detect_straight_draws(hole_ranks, board_ranks)
    oc = _detect_overcards(hole_ranks, board_ranks)

    return HandClassification(
        made_hand=made,
        has_flush_draw=fd,
        has_backdoor_fd=bfd,
        has_oesd=oesd,
        has_gutshot=gut,
        has_backdoor_sd=bsd,
        has_overcards=oc,
    )


def _classify_made(hole_ranks: list[int], board_ranks: list[int]) -> str:
    """Classify the made hand type using hole + board ranks."""
    board_counter = Counter(board_ranks)
    all_counter = Counter(hole_ranks + board_ranks)

    hi, lo = max(hole_ranks), min(hole_ranks)
    board_max = max(board_ranks) if board_ranks else 0
    sorted_board = sorted(board_ranks, reverse=True)

    # Three of a kind using a hole card = set
    for r in hole_ranks:
        if all_counter[r] >= 3 and board_counter[r] >= 2:
            # Trips (board pair + hole card matches) — weaker than set
            pass
        elif all_counter[r] >= 3 and hole_ranks.count(r) == 2:
            # Pocket pair hit set on board
            return "set"
        elif all_counter[r] >= 3 and board_counter[r] >= 1 and hole_ranks.count(r) == 1:
            # One hole card matches board pair — trips
            return "set"  # treat trips as set for simplicity

    # Check for two pair using hole cards
    hole_pairs_on_board = sum(1 for r in set(hole_ranks) if r in board_ranks)
    if hole_pairs_on_board >= 2 and hi != lo:
        return "two_pair"
    if hole_pairs_on_board >= 1 and hi == lo:
        # Pocket pair + board card matches another hole card → overpair/pair
        pass
    if hi != lo and hi in board_ranks and lo in board_ranks:
        return "two_pair"

    # Overpair: pocket pair above all board cards
    if hi == lo and hi > board_max:
        return "overpair"

    # Top pair: one hole card matches highest board card
    if board_max in hole_ranks:
        return "top_pair"

    # Middle pair: hole card matches a middle board card
    if len(sorted_board) >= 2:
        mid_ranks = sorted_board[1:]  # everything except top card
        for r in hole_ranks:
            if r in mid_ranks:
                return "mid_pair"

    # Low pair: pocket pair below board
    if hi == lo and hi < board_max:
        return "low_pair"

    # Any other pair
    for r in hole_ranks:
        if r in board_ranks:
            return "low_pair"

    return "high_card"


def _detect_flush_draws(
    hole_suits: list, board_suits: list,
) -> tuple[bool, bool]:
    """Detect flush draw (4 suited) and backdoor flush draw (3 suited).

    Returns (has_flush_draw, has_backdoor_fd).
    Only counts draws using at least one hole card.
    """
    all_suits = hole_suits + board_suits
    suit_counter = Counter(all_suits)
    hole_suit_set = set(hole_suits)

    has_fd = False
    has_bfd = False

    for suit, count in suit_counter.items():
        if suit not in hole_suit_set:
            continue  # must use a hole card
        if count >= 4 and len(board_suits) < 5:
            # 4 suited with room for river = flush draw
            # If 5 community cards, it's already made or not
            has_fd = True
        elif count == 3 and len(board_suits) <= 3:
            # 3 suited on flop = backdoor FD
            has_bfd = True

    # If we already have flush draw, backdoor is irrelevant
    if has_fd:
        has_bfd = False

    return (has_fd, has_bfd)


def _detect_straight_draws(
    hole_ranks: list[int], board_ranks: list[int],
) -> tuple[bool, bool, bool]:
    """Detect OESD, gutshot, and backdoor straight draw.

    Returns (has_oesd, has_gutshot, has_backdoor_sd).
    """
    all_unique = sorted(set(hole_ranks + board_ranks))
    hole_set = set(hole_ranks)

    has_oesd = False
    has_gutshot = False
    has_bsd = False

    # Check all 5-rank windows for straight potential
    # Ranks: 2-14 (A=14), also check wheel (A,2,3,4,5)
    windows: list[set[int]] = []
    for high in range(6, 15):  # 6 to 14 (straights 2-6 through T-A)
        windows.append(set(range(high - 4, high + 1)))
    # Wheel: A-2-3-4-5
    windows.append({14, 2, 3, 4, 5})

    for window in windows:
        matched = window & set(all_unique)
        uses_hole = bool(window & hole_set)

        if not uses_hole:
            continue  # straight draw must use a hole card

        missing = len(window) - len(matched)

        if missing == 1:
            # 4 of 5 ranks present → check if OESD or gutshot
            gap_rank = (window - set(all_unique)).pop()
            window_sorted = sorted(window)
            # OESD: gap is at the ends
            if gap_rank == min(window_sorted) or gap_rank == max(window_sorted):
                has_oesd = True
            else:
                has_gutshot = True
        elif missing == 2 and len(board_ranks) <= 3:
            # 3 of 5 ranks on flop = backdoor SD
            has_bsd = True

    # OESD subsumes gutshot for the same window
    return (has_oesd, has_gutshot and not has_oesd, has_bsd)


def _detect_overcards(
    hole_ranks: list[int], board_ranks: list[int],
) -> bool:
    """Both hole cards above all board cards."""
    if not board_ranks:
        return False
    board_max = max(board_ranks)
    return all(r > board_max for r in hole_ranks)
