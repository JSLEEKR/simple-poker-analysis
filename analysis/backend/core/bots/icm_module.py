"""ICM (Independent Chip Model) correction module.

Detects tournament stage and computes risk premium adjustments
for preflop and postflop decisions.

Tournament stages:
  EARLY    : >70% players remaining
  MIDDLE   : 50-70% remaining
  BUBBLE   : near money (money_positions + 1-2)
  FT_BUBBLE: near final table (10-11 remaining for 9-max)
  FINAL_TABLE: ≤9 remaining
  HEADS_UP : 2 remaining
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)


class TournamentStage(str, Enum):
    EARLY = "early"
    MIDDLE = "middle"
    BUBBLE = "bubble"
    FT_BUBBLE = "ft_bubble"
    FINAL_TABLE = "final_table"
    HEADS_UP = "heads_up"


@dataclass
class ICMContext:
    """Tournament context for ICM calculations."""

    total_entrants: int = 9
    players_remaining: int = 9
    money_positions: int = 3      # how many places get paid
    my_stack: int = 0
    avg_stack: int = 0
    biggest_stack: int = 0
    smallest_stack: int = 0
    big_blind: int = 0
    registration_open: bool = True   # True while late-reg is open
    starting_chips: int = 0          # starting stack for entry-stage calc

    @property
    def stage(self) -> TournamentStage:
        if self.players_remaining <= 2:
            return TournamentStage.HEADS_UP

        is_large = self.total_entrants > 18

        if is_large:
            # Large tournament: FT concepts exist separately from bubble
            if self.players_remaining <= 9:
                return TournamentStage.FINAL_TABLE
            if self.players_remaining <= 11:
                return TournamentStage.FT_BUBBLE
            if self.players_remaining <= self.money_positions + 2:
                return TournamentStage.BUBBLE
        else:
            # Small tournament (SNG): no separate FT concept.
            # BUBBLE when near the money.
            if self.players_remaining <= self.money_positions + 2:
                return TournamentStage.BUBBLE

        ratio = self.players_remaining / max(self.total_entrants, 1)
        if ratio > 0.70:
            return TournamentStage.EARLY
        return TournamentStage.MIDDLE

    @property
    def stack_ratio(self) -> float:
        """My stack relative to average (1.0 = average)."""
        return self.my_stack / max(self.avg_stack, 1)

    @property
    def stack_in_bb(self) -> float:
        return self.my_stack / max(self.big_blind, 1)


def detect_stage(
    players_remaining: int,
    total_entrants: int = 9,
    money_positions: int = 3,
) -> TournamentStage:
    """Quick tournament stage detection."""
    ctx = ICMContext(
        total_entrants=total_entrants,
        players_remaining=players_remaining,
        money_positions=money_positions,
    )
    return ctx.stage


def compute_risk_premium(ctx: ICMContext) -> float:
    """Compute ICM risk premium (0.0 to 0.50).

    Higher risk premium → tighter play (narrower ranges).
    The returned value is a fraction by which to REDUCE ranges.
    E.g., risk_premium=0.20 → use 80% of original range width.

    Based on Bencb masterclass ICM adjustments:
    - Bubble: ×1.5-2.0 tighter
    - FT bubble: ×1.2-1.5 tighter
    - Chip leader: can be looser
    - Short stack: tighter (survive to money)
    """
    stage = ctx.stage
    stack_ratio = ctx.stack_ratio

    # Base risk premium by stage
    base_rp: dict[TournamentStage, float] = {
        TournamentStage.EARLY: 0.0,
        TournamentStage.MIDDLE: 0.05,
        TournamentStage.BUBBLE: 0.30,
        TournamentStage.FT_BUBBLE: 0.20,
        TournamentStage.FINAL_TABLE: 0.10,
        TournamentStage.HEADS_UP: 0.0,
    }

    rp = base_rp.get(stage, 0.0)

    # Stack-relative adjustment
    if stage in (TournamentStage.BUBBLE, TournamentStage.FT_BUBBLE):
        if stack_ratio > 1.5:
            # Chip leader: can EXPLOIT others' ICM pressure
            rp *= 0.50  # much less risk premium (play looser)
        elif stack_ratio < 0.6:
            # Short stack: survive to money → more risk premium
            rp *= 1.40
        elif stack_ratio < 0.8:
            rp *= 1.20

    # Mid stack near bubble: high risk premium (most to lose)
    if stage == TournamentStage.BUBBLE and 0.8 <= stack_ratio <= 1.2:
        rp *= 1.15  # mid stacks have most ICM pressure

    return min(rp, 0.50)  # cap at 50% range reduction


def adjust_range_width(
    base_freq: float,
    ctx: ICMContext,
) -> float:
    """Adjust a frequency/range width for ICM.

    Args:
        base_freq: Original frequency (0-1).
        ctx: Tournament context.

    Returns:
        Adjusted frequency accounting for ICM risk premium.
    """
    rp = compute_risk_premium(ctx)
    adjusted = base_freq * (1.0 - rp)
    return max(adjusted, 0.02)  # never reduce to zero


def icm_bluff_adjustment(ctx: ICMContext) -> float:
    """Multiplier for bluff frequencies under ICM.

    Near bubble/FT → reduce bluffing.
    Chip leader → can bluff more (exploiting others' tightness).
    """
    stage = ctx.stage
    stack_ratio = ctx.stack_ratio

    if stage == TournamentStage.BUBBLE:
        if stack_ratio > 1.5:
            return 1.20  # chip leader exploits ICM
        return 0.50  # everyone else bluffs less

    if stage == TournamentStage.FT_BUBBLE:
        if stack_ratio > 1.5:
            return 1.10
        return 0.65

    if stage == TournamentStage.FINAL_TABLE:
        if stack_ratio > 1.3:
            return 1.05
        return 0.80

    return 1.0  # early/middle/HU: no adjustment


def icm_should_avoid_allin(ctx: ICMContext, hand_bucket: int) -> bool:
    """Check if all-in should be avoided due to ICM or deep-stack play.

    Deep-stacked players should avoid all-in with weak hands, regardless
    of registration status. The threshold scales with stack depth:
    deeper stacks require stronger hands to justify all-in.

    During registration (depth-based):
      - 200bb+: only MONSTER (bucket 4) — too deep for all-in
      - 100-200bb: only STRONG+ (bucket >= 3)
      - 50-100bb: avoid with AIR/WEAK (bucket < 2)
      - <50bb: no restriction (push/fold territory)

    After registration closes (ICM pressure):
      - 50bb+: avoid with AIR/WEAK/MEDIUM for non-leaders
      - 30-50bb: avoid with AIR on bubble

    Args:
        ctx: Tournament context.
        hand_bucket: 0=AIR, 1=WEAK, 2=MEDIUM, 3=STRONG, 4=MONSTER.

    Returns:
        True if all-in should be avoided.
    """
    stack_bb = ctx.stack_in_bb

    if ctx.registration_open:
        # During registration: depth-proportional restrictions
        # The deeper the stack, the stronger the hand needed for all-in
        if stack_bb >= 200:
            # Extremely deep: only MONSTER justifies all-in
            return hand_bucket < 4
        if stack_bb >= 100:
            # Very deep: only STRONG+ hands
            return hand_bucket < 3
        if stack_bb >= 50:
            # Deep: avoid with AIR/WEAK
            return hand_bucket < 2
        return False  # short stacks play normal push/fold

    # --- After registration closes: full ICM pressure ---

    # Deep-stacked (50bb+): only all-in with STRONG+ hands
    if stack_bb >= 50:
        if hand_bucket >= 3:
            return False  # STRONG/MONSTER: all-in OK
        # Chip leader can be slightly looser
        if ctx.stack_ratio > 1.5 and hand_bucket >= 2:
            return False
        return True  # avoid all-in with MEDIUM or worse

    # Mid-stack (30-50bb): tighter all-in requirements
    if stack_bb >= 30:
        if hand_bucket >= 3:
            return False  # STRONG+: all-in OK
        # Bubble/FT bubble: MEDIUM also blocked
        if ctx.stage in (TournamentStage.BUBBLE, TournamentStage.FT_BUBBLE):
            return True
        # Chip leader + MEDIUM: OK
        if ctx.stack_ratio > 1.5 and hand_bucket >= 2:
            return False
        return hand_bucket < 2  # MEDIUM OK only for non-bubble

    # Transition zone (16-30bb): avoid all-in with AIR/WEAK
    if stack_bb >= 16:
        if hand_bucket >= 2:
            return False  # MEDIUM+: all-in OK
        return True  # AIR/WEAK: use standard raise instead

    return False  # short stacks (<16bb) play normal push/fold


def icm_tightness_modifier(ctx: ICMContext) -> float:
    """Compute a tightness multiplier for post-reg ICM situations.

    After reg closes, all decisions tighten based on stack and stage.
    Returns a multiplier (< 1.0 = tighter, 1.0 = no change).
    """
    if ctx.registration_open:
        return 1.0

    stage = ctx.stage
    stack_ratio = ctx.stack_ratio
    stack_bb = ctx.stack_in_bb

    # Base tightness by stage (post-reg)
    if stage == TournamentStage.BUBBLE:
        base = 0.70  # 30% tighter
    elif stage == TournamentStage.FT_BUBBLE:
        base = 0.78
    elif stage == TournamentStage.FINAL_TABLE:
        base = 0.85
    elif stage == TournamentStage.MIDDLE:
        base = 0.90
    else:
        base = 1.0

    # Short stack: tighter (preserve tournament life)
    if stack_bb < 20:
        base *= 0.90

    # Chip leader: can be looser
    if stack_ratio > 1.5:
        base = min(base * 1.25, 1.0)

    return base


def entry_stage_bluff_modifier(ctx: ICMContext) -> float:
    """Compute bluff frequency modifier based on entry stage.

    During registration:
      Early (stack > 80% starting): conservative (0.75x)
      Mid   (40-80% starting):      normal (1.0x)
      Late  (< 40% starting):       slightly more (1.15x) — elimination pressure

    After registration closes:
      Reduce bluffs based on stack depth (deep = less bluff).
    """
    starting = ctx.starting_chips
    if starting <= 0:
        return 1.0

    my_stack = ctx.my_stack
    ratio = my_stack / starting

    if ctx.registration_open:
        # During registration: entry stage modifier
        if ratio > 0.80:
            return 0.75   # early in entry — conservative, protect chips
        if ratio > 0.40:
            return 1.0    # normal play
        return 1.15       # late in entry — slight pressure, more bluffs
    else:
        # After reg closes: bb-depth-based modifier
        stack_bb = ctx.stack_in_bb
        if stack_bb >= 50:
            return 0.75   # deep-stacked: less bluffing
        if stack_bb >= 30:
            return 0.85
        if stack_bb >= 15:
            return 1.0    # normal
        return 1.10       # short-stacked: slightly more (fold equity)


def build_icm_context_from_state(
    state, bot_seat: int,
    registration_open: bool = True,
    starting_chips: int = 0,
) -> ICMContext:
    """Build ICM context from a GameState object.

    Args:
        state: GameState with seats, big_blind, etc.
        bot_seat: Bot's seat number (1-based).
        registration_open: Whether late registration is still open.
        starting_chips: Starting stack size for entry-stage calculations.
    """
    active_seats = [ps for ps in state.seats if not ps.is_eliminated]
    stacks = [ps.stack + ps.current_bet for ps in active_seats]

    if not stacks:
        return ICMContext()

    bot_player = state.seats[bot_seat - 1]
    my_stack = bot_player.stack + bot_player.current_bet

    return ICMContext(
        total_entrants=len(state.seats),  # total seats = entrants
        players_remaining=len(active_seats),
        money_positions=3,  # default 9-man: top 3 paid
        my_stack=my_stack,
        avg_stack=sum(stacks) // len(stacks),
        biggest_stack=max(stacks),
        smallest_stack=min(stacks),
        big_blind=state.big_blind,
        registration_open=registration_open,
        starting_chips=starting_chips,
    )
