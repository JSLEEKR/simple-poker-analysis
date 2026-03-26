"""CFR2Bot (Lv6) — Rule-based preflop + real-time postflop subgame solving.

Preflop:
  Use RYE range tables directly as a lookup — instant, no solving.
  Convert bot's hole cards to canonical notation, check if in range,
  and pick action (raise/call/fold) based on the category.

  Betting sizes are derived from RYE range notes per stack depth:
    Open (non-SB): 2.5x@100bb, 2.3x@30-60bb, 2x@20bb
    Open (SB):     3x BB (limp/raise mixed strategy)
    3bet IP:       3.5x@100bb, 3x@30-60bb, 6bb@20bb
    3bet OOP:      4.5x@100bb, 4.0-4.2x@40-60bb, 3.5x@30bb, 7.5bb@20bb
    4bet:          2.5-2.8x 3bet@100bb, 13bb@40-60bb
    Squeeze:       11bb@100bb, 9bb@40bb, 7.5bb@20bb

  SB uses limp/raise mixed strategy at all stack depths:
    - "open" color hands  -> raise 3x BB
    - "limp" color hands  -> limp (call to BB)
    - other               -> fold

  BB vs SB limp uses defending ranges (09_Defending/BB vs SB Limp):
    - ISO raise to 3.5x BB (4x at 50bb+)
    - Check behind otherwise

Postflop:
  Load opponent's range from RYE, expand to combos, build subgame tree,
  and run time-budgeted DCFR to get near-equilibrium strategy.

Falls back to hand-strength heuristics when the solver doesn't have
enough iterations or no range file is available.
"""

from __future__ import annotations

import logging
import random
from typing import TYPE_CHECKING

from backend.core.bots.base_bot import BaseBot, BotAction, BotConfig
from backend.core.bots.hand_strength import (
    board_hand_percentile,
    get_preflop_bucket,
    has_nut_blocker,
    range_hand_percentile,
)
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState, Street
from backend.core.solver.range_manager import RangeManager
from backend.core.solver.subgame import (
    SubgameActionLabel,
    SubgameConfig,
    build_subgame,
    count_nodes,
)
from backend.core.bots.draw_detection import classify_hand_draws
from backend.core.bots.icm_module import (
    build_icm_context_from_state,
    compute_risk_premium,
    entry_stage_bluff_modifier,
    icm_bluff_adjustment,
    icm_should_avoid_allin,
    icm_tightness_modifier,
)
from backend.core.bots.villain_profile import ExploitAdjustments, ProfileTracker
from backend.core.solver.board_texture import classify_board
from backend.core.solver.hand_buckets import classify_hand
from backend.core.solver.presolve_cache import PresolveCache, PresolveKey
from backend.core.solver.realtime_solver import RealtimeSolver, SolverConfig

if TYPE_CHECKING:
    from backend.core.engine.deck import Card

logger = logging.getLogger(__name__)

# Canonical rank int -> char for hand notation
_RANK_CHAR: dict[int, str] = {
    14: "A", 13: "K", 12: "Q", 11: "J", 10: "T",
    9: "9", 8: "8", 7: "7", 6: "6", 5: "5", 4: "4", 3: "3", 2: "2",
}


def _hole_to_notation(c1: Card, c2: Card) -> str:
    """Convert two hole cards to canonical hand notation (e.g. 'AKs', 'QQ', 'T9o')."""
    r1, r2 = c1.rank, c2.rank
    hi, lo = max(r1, r2), min(r1, r2)
    hi_c = _RANK_CHAR.get(hi, "?")
    lo_c = _RANK_CHAR.get(lo, "?")
    if hi == lo:
        return f"{hi_c}{lo_c}"  # pair: "AA"
    if c1.suit == c2.suit:
        return f"{hi_c}{lo_c}s"  # suited: "AKs"
    return f"{hi_c}{lo_c}o"  # offsuit: "AKo"

# Map subgame action labels -> engine ActionType
_LABEL_TO_ACTION: dict[SubgameActionLabel, ActionType] = {
    SubgameActionLabel.FOLD: ActionType.FOLD,
    SubgameActionLabel.CHECK: ActionType.CHECK,
    SubgameActionLabel.CALL: ActionType.CALL,
    SubgameActionLabel.RAISE_HALF: ActionType.RAISE,
    SubgameActionLabel.RAISE_POT: ActionType.RAISE,
    SubgameActionLabel.RAISE_2X: ActionType.RAISE,
    SubgameActionLabel.ALLIN: ActionType.ALLIN,
}

# Time budget multiplier per street (earlier streets = more time)
_STREET_TIME_MULT: dict[Street, float] = {
    Street.PREFLOP: 1.2,
    Street.FLOP: 1.0,
    Street.TURN: 0.8,
    Street.RIVER: 0.6,
}

# C-bet base frequency by (PFA position, Caller position)
# Based on Bencb masterclass position-aware C-bet ranges
_CBET_BASE_FREQ: dict[tuple[str, str], float] = {
    # EP open: low frequency
    ("UTG", "UTG+1"): 0.30, ("UTG", "MP"): 0.30, ("UTG", "HJ"): 0.30,
    ("UTG", "CO"): 0.30, ("UTG", "BU"): 0.30, ("UTG", "BB"): 0.35,
    ("UTG+1", "MP"): 0.30, ("UTG+1", "HJ"): 0.35, ("UTG+1", "CO"): 0.35,
    ("UTG+1", "BU"): 0.35, ("UTG+1", "BB"): 0.40,
    # MP open: moderate
    ("MP", "HJ"): 0.40, ("MP", "CO"): 0.45, ("MP", "BU"): 0.45,
    ("MP", "BB"): 0.45,
    # HJ open: moderate-high
    ("HJ", "CO"): 0.45, ("HJ", "BU"): 0.50, ("HJ", "BB"): 0.50,
    # CO open: high
    ("CO", "BU"): 0.55, ("CO", "BB"): 0.55,
    # BU open vs blinds: highest
    ("BU", "SB"): 0.60, ("BU", "BB"): 0.65,
    # SB open
    ("SB", "BB"): 0.50, ("BTN/SB", "BB"): 0.55,
}


class CFR2Bot(BaseBot):
    """Lv6: Real-time subgame solving with RYE preflop ranges."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._range_mgr = RangeManager.get_instance()

        # Configurable params from BotConfig.custom_params
        cp = self.config.custom_params
        self._solve_time: float = cp.get("solve_time", 0.5)
        self._depth_limit: int = cp.get("depth_limit", 0)
        self._max_iterations: int = cp.get("max_iterations", 200)
        self._raise_fractions: tuple[float, ...] = tuple(
            cp.get("raise_fractions", [0.5, 1.0, 2.0])
        )

        # Pre-solve cache (shared singleton — loaded once for all bots)
        self._presolve_cache = PresolveCache.get_instance()
        if not self._presolve_cache.is_loaded:
            self._presolve_cache.load()

        # Opponent profiling (shared across hands in a session)
        self._profile_tracker = ProfileTracker()

        # Multi-street bluff tracking (Fix 3)
        self._bluff_streets: set[str] = set()  # streets we bluffed on this hand
        self._last_bluff_hand: int = -1  # hand_number for reset

        # ICM / tournament context (set by TournamentManager)
        self._registration_open: bool = True
        self._starting_chips: int = 0

    def decide_action(self, state: GameState) -> BotAction:

        # Update opponent profiles from action history
        self._update_profiles(state)

        valid = self.get_valid_actions(state)
        if not valid:
            return BotAction(
                action=Action(type=ActionType.FOLD, amount=0),
                reasoning="no valid actions",
            )

        player = state.seats[self.seat - 1]
        hole = player.hole_cards
        if not hole or len(hole) < 2:
            return self._default_action(valid, "no hole cards")

        # ====== PREFLOP: Rule-based using RYE range tables (instant) ======
        if state.street == Street.PREFLOP:
            return self._preflop_decision(state, valid, hole, player)

        # ====== POSTFLOP: Real-time subgame solving ======
        return self._postflop_decision(state, valid, hole, player)

    # =================================================================
    # Betting size helpers (from RYE range notes)
    # =================================================================

    @staticmethod
    def _open_raise_to(effective_bb: int, position: str, bb: int) -> int:
        """Open raise-to amount.  SB=3x BB, others vary by stack depth."""
        pos = position.upper()
        if pos in ("SB", "BTN/SB"):
            return int(bb * 3)
        if effective_bb >= 100:
            return int(bb * 2.5)
        if effective_bb >= 30:
            return int(bb * 2.3)
        if effective_bb >= 16:
            return int(bb * 2.0)
        return 0  # push zone

    @staticmethod
    def _threeb_to(effective_bb: int, position: str, open_amount: int, bb: int) -> int:
        """3bet raise-to amount (multiplier of open raise or fixed bb)."""
        pos = position.upper()
        is_oop = pos in ("SB", "BB", "BTN/SB")

        if effective_bb <= 20:
            return int(bb * 7.5) if is_oop else int(bb * 6)

        if effective_bb >= 100:
            mult = 4.5 if is_oop else 3.5
        elif effective_bb >= 50:
            if pos == "BB":
                mult = 4.2
            elif pos in ("SB", "BTN/SB"):
                mult = 4.0
            else:
                mult = 3.0
        elif effective_bb >= 40:
            if pos in ("SB", "BTN/SB"):
                mult = 4.2
            elif pos == "BB":
                mult = 4.0
            else:
                mult = 3.0
        else:  # 21-39bb
            mult = 3.5 if is_oop else 3.0

        return int(open_amount * mult)

    @staticmethod
    def _fourbet_to(effective_bb: int, position: str, threeb_amount: int, bb: int) -> int:
        """4bet raise-to amount."""
        if effective_bb >= 100:
            is_oop = position.upper() in ("SB", "BB", "BTN/SB")
            mult = 2.8 if is_oop else 2.5
            return int(threeb_amount * mult)
        return int(bb * 13)

    @staticmethod
    def _squeeze_to(effective_bb: int, bb: int) -> int:
        """Squeeze raise-to amount."""
        if effective_bb >= 100:
            return int(bb * 11)
        if effective_bb >= 40:
            return int(bb * 9)
        return int(bb * 7.5)

    @staticmethod
    def _bb_iso_raise_to(effective_bb: int, bb: int) -> int:
        """BB ISO raise vs SB limp."""
        if effective_bb >= 50:
            return int(bb * 4)
        return int(bb * 3.5)

    @staticmethod
    def _hu_open_to(effective_bb: int, bb: int) -> int:
        """HU SB open raise size (varying by stack)."""
        if effective_bb >= 50:
            return int(bb * 2.5)
        if effective_bb >= 35:
            return int(bb * 2.2)
        return int(bb * 2.0)

    @staticmethod
    def _hu_3bet_to(effective_bb: int, open_amount: int) -> int:
        """HU BB 3bet size (OOP, multiplier of open raise)."""
        if effective_bb >= 40:
            return int(open_amount * 4.0)
        if effective_bb >= 30:
            return int(open_amount * 3.8)
        return int(open_amount * 3.5)

    # =================================================================
    # Preflop action history parsing
    # =================================================================

    def _get_action_history(self) -> list[dict]:
        """Get action history injected by TournamentManager."""
        return getattr(self, "_action_history", None) or []

    def _parse_preflop_history(self, state: GameState) -> tuple[list[dict], list[dict]]:
        """Parse preflop raises and callers from real action history.

        Returns:
            (raises, callers) where each entry has seat, position, amount.
        """
        history = self._get_action_history()
        preflop = [a for a in history if a.get("street") == "preflop"]

        raises: list[dict] = []
        callers: list[dict] = []

        for a in preflop:
            seat_num = a["seat_number"]
            if seat_num < 1 or seat_num > len(state.seats):
                continue
            pos = state.seats[seat_num - 1].position

            if a["action_type"] in ("raise", "allin"):
                raises.append({"seat": seat_num, "position": pos, "amount": a["amount"]})
            elif a["action_type"] == "call":
                callers.append({"seat": seat_num, "position": pos, "amount": a["amount"]})

        return raises, callers

    def _estimate_raise_size(self, state: GameState) -> float:
        """Current bet as a multiple of BB."""
        if state.current_bet <= state.big_blind:
            return 0.0
        return state.current_bet / state.big_blind

    @staticmethod
    def _sb_limped(callers: list[dict]) -> bool:
        """Check if SB limped (called without raising)."""
        for c in callers:
            pos = c.get("position", "").upper()
            if pos in ("SB", "BTN/SB"):
                return True
        return False

    # =================================================================
    # Preflop rule-based decision (main router)
    # =================================================================

    def _preflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player,
    ) -> BotAction:
        """Preflop: look up bot's hand in RYE range table and act accordingly."""
        hand_notation = _hole_to_notation(hole[0], hole[1])

        # Compute effective BB for stack-size matching
        opp = self._find_primary_opponent(state)
        if opp is None:
            effective_bb = max(player.stack // state.big_blind, 1)
        else:
            effective_stack = min(
                player.stack + player.current_bet,
                opp.stack + opp.current_bet,
            )
            effective_bb = max(effective_stack // state.big_blind, 1)

        # Parse real action history from TournamentManager
        raises, callers = self._parse_preflop_history(state)
        raise_count = len(raises)

        # ★ Facing an all-in: use dedicated tight calling handler
        if raises and self._is_facing_allin(state, raises):
            return self._preflop_vs_allin(
                state, valid, player, hand_notation, effective_bb, raises,
            )

        # Check for Heads-Up (only 2 players at table)
        total_players = sum(1 for ps in state.seats if not ps.is_eliminated)
        if total_players == 2:
            return self._preflop_hu(
                state, valid, player, hand_notation, effective_bb,
                raises, callers,
            )

        # Push/fold zone: <=15bb (non-SB positions use pure push/fold)
        if effective_bb <= 15:
            pos = player.position.upper()
            if pos in ("SB", "BTN/SB") and raise_count == 0:
                # SB at 15bb has mixed strategy: push/raise/limp
                return self._sb_preflop_open(
                    state, valid, player, hand_notation, effective_bb,
                    is_short=True,
                )
            return self._push_fold_decision(
                state, valid, player, hand_notation, effective_bb,
                raises,
            )

        if raise_count == 0:
            # No raise yet
            pos = player.position.upper()
            if pos == "BB" and self._sb_limped(callers):
                return self._bb_vs_sb_limp(
                    state, valid, player, hand_notation, effective_bb,
                )
            if pos in ("SB", "BTN/SB"):
                return self._sb_preflop_open(
                    state, valid, player, hand_notation, effective_bb,
                )
            return self._preflop_open(
                state, valid, player, hand_notation, effective_bb,
            )
        elif raise_count == 1:
            return self._preflop_vs_raise(
                state, valid, player, hand_notation, effective_bb,
                raises[0], callers,
            )
        elif raise_count == 2:
            return self._preflop_vs_3bet(
                state, valid, player, hand_notation, effective_bb,
                raises[1],
            )
        else:
            return self._preflop_vs_4bet(
                state, valid, player, hand_notation, effective_bb,
            )

    # =================================================================
    # Push/Fold (<=15bb, non-SB)
    # =================================================================

    @staticmethod
    def _push_ev(
        stack_bb: float,
        pot_bb: float,
        fold_equity: float,
        equity_when_called: float,
    ) -> float:
        """Calculate expected value of an all-in push.

        EV(push) = FE × pot + (1-FE) × [eq × (pot + 2×stack) - (1-eq) × stack]

        Args:
            stack_bb: Our stack in BB.
            pot_bb: Current pot in BB (blinds + antes).
            fold_equity: Probability opponent folds (0-1).
            equity_when_called: Our equity vs opponent's calling range (0-1).

        Returns:
            Expected value in BB. Positive = profitable push.
        """
        # When opponent folds, we gain the pot
        ev_fold = fold_equity * pot_bb

        # When called: we risk our stack to win pot + opponent's stack
        ev_call_win = equity_when_called * (pot_bb + 2 * stack_bb)
        ev_call_lose = (1.0 - equity_when_called) * stack_bb
        ev_called = (1.0 - fold_equity) * (ev_call_win - ev_call_lose)

        return ev_fold + ev_called

    def _estimate_fold_equity(
        self, state: GameState, player, effective_bb: int,
    ) -> float:
        """Estimate fold equity based on position, stack, and opponent profile.

        Late position + shallow stacks → higher fold equity.
        Tight opponents → higher fold equity.
        Calling stations → lower fold equity.
        """
        # Base fold equity by position (later = more folds expected)
        pos = player.position.upper()
        pos_fe: dict[str, float] = {
            "UTG": 0.35, "UTG+1": 0.38, "MP": 0.42, "HJ": 0.48,
            "CO": 0.55, "BU": 0.62, "SB": 0.50, "BTN/SB": 0.55, "BB": 0.30,
        }
        base_fe = pos_fe.get(pos, 0.45)

        # Stack adjustment: shorter stacks have less fold equity
        # (opponents get better pot odds to call)
        if effective_bb <= 6:
            base_fe *= 0.55   # very short: opponents call wide
        elif effective_bb <= 10:
            base_fe *= 0.70
        elif effective_bb <= 15:
            base_fe *= 0.85   # still reduced at 11-15bb

        # Opponent profile adjustment
        opp = self._find_primary_opponent(state)
        if opp:
            opp_profile = self._profile_tracker.get_profile(opp.seat)
            ptype = opp_profile.player_type
            if ptype == "FISH":
                base_fe *= 0.70  # fish call too wide
            elif ptype == "NIT":
                base_fe *= 1.20  # nits fold too much

        return min(base_fe, 0.75)

    # =================================================================
    # Facing All-in (any stack depth)
    # =================================================================

    def _is_facing_allin(self, state: GameState, raises: list[dict]) -> bool:
        """Check if the last raiser is all-in."""
        if not raises:
            return False
        last_raise = raises[-1]
        raiser_seat = last_raise.get("seat") or last_raise.get("seat_number")
        if raiser_seat is None:
            return False
        raiser = state.seats[raiser_seat - 1]
        return raiser.is_allin

    def _preflop_vs_allin(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
        raises: list[dict],
    ) -> BotAction:
        """Dedicated handler for facing a preflop all-in.

        Uses tighter calling requirements than standard vs-raise logic:
        - Position-based minimum hand bucket
        - Pot odds + equity verification
        - ICM risk premium adjustment
        - Stack-depth scaling
        """
        bb = state.big_blind
        hole = player.hole_cards
        bucket = get_preflop_bucket(hole[0], hole[1]) if hole and len(hole) >= 2 else 0

        # Identify the all-in raiser's position
        last_raise = raises[-1]
        raiser_pos = last_raise.get("position", "")

        # Calculate pot odds
        to_call = state.current_bet - player.current_bet
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        pot_with_call = pot_total + street_bets + to_call
        pot_odds = to_call / max(pot_with_call, 1) if to_call > 0 else 0.0

        # Approximate preflop equity from bucket (0-7)
        # Bucket 7=~68%, 6=~62%, 5=~57%, 4=~52%, 3=~47%, 2=~42%, 1=~37%, 0=~32%
        equity_approx = 0.30 + bucket * 0.055

        # ICM adjustment
        icm_ctx = self._build_icm_ctx(state)
        rp = compute_risk_premium(icm_ctx)

        # Required equity: pot odds + ICM premium + safety margin
        required_equity = pot_odds + rp * 0.5 + 0.05

        # Position-based minimum bucket for calling an all-in
        # EP all-in = very strong range → need strong hand to call
        # LP all-in = wider range → can call wider
        if raiser_pos in ("UTG", "UTG+1", "MP"):
            min_bucket = 6  # JJ+, AKs
        elif raiser_pos in ("HJ", "CO"):
            min_bucket = 5  # TT+, AQs+, AKo
        elif raiser_pos in ("BU", "BTN", "SB", "BTN/SB"):
            min_bucket = 4  # 88+, AJs+, AQo+
        else:
            min_bucket = 5  # default

        # Stack depth adjustment
        if effective_bb <= 10:
            # Very short: pot odds are favorable, loosen slightly
            min_bucket = max(min_bucket - 1, 3)
        elif effective_bb >= 30:
            # Deep: tighten (more chips at risk)
            min_bucket = min(min_bucket + 1, 7)

        # Multiple all-in raises: tighten further (indicates strength)
        allin_count = sum(1 for r in raises if state.seats[(r.get("seat") or r.get("seat_number", 1)) - 1].is_allin)
        if allin_count >= 2:
            min_bucket = max(min_bucket, 6)  # vs multiple all-ins: JJ+ AKs only

        logger.info(
            "preflop-vs-allin: %s bucket=%d vs %s ebb=%dbb "
            "pot_odds=%.2f equity=%.2f required=%.2f min_bucket=%d",
            hand_notation, bucket, raiser_pos, effective_bb,
            pot_odds, equity_approx, required_equity, min_bucket,
        )

        # Decision: call if bucket sufficient AND equity covers pot odds
        if bucket >= min_bucket and equity_approx >= required_equity:
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=(
                        f"preflop-vs-allin: {hand_notation} bucket={bucket} "
                        f"vs {raiser_pos}, call (eq={equity_approx:.0%} > {required_equity:.0%})"
                    ),
                )
            if ActionType.ALLIN in valid:
                amount = player.current_bet + player.stack
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=amount),
                    reasoning=(
                        f"preflop-vs-allin: {hand_notation} bucket={bucket} "
                        f"vs {raiser_pos}, rejam"
                    ),
                )

        # Not strong enough → fold
        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"preflop-vs-allin: {hand_notation} bucket={bucket} < {min_bucket}, check",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"preflop-vs-allin: {hand_notation} bucket={bucket} < {min_bucket}, fold",
        )

    def _push_fold_decision(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
        raises: list[dict],
    ) -> BotAction:
        """Short stack (<=15bb): range + EV-based push/fold.

        Uses RYE range as primary, then EV formula for marginal hands.
        """
        bb = state.big_blind

        # Check openraising range for push (primary)
        open_range = self._range_mgr.get_range(
            position=player.position,
            effective_bb=effective_bb,
            category="openraising",
        )
        if hand_notation in open_range:
            if ActionType.ALLIN in valid:
                amount = player.current_bet + player.stack
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=amount),
                    reasoning=f"push/fold({effective_bb}bb): {hand_notation} in range, jam",
                )

        # Facing a raise -- check calling range (use tighter calling_rejams)
        if raises:
            opener_pos = raises[0].get("position")
            call_range = self._range_mgr.get_range(
                position=player.position,
                effective_bb=effective_bb,
                category="calling_rejams",
                vs_position=opener_pos,
            )
            if not call_range:
                # Fallback to flatting range if calling_rejams not available
                call_range = self._range_mgr.get_range(
                    position=player.position,
                    effective_bb=effective_bb,
                    category="flatting",
                    vs_position=opener_pos,
                    filter_action="call",
                )
            if hand_notation in call_range:
                # Additional equity gate: require minimum hand bucket
                hole = player.hole_cards
                bucket = get_preflop_bucket(hole[0], hole[1]) if hole and len(hole) >= 2 else 0
                min_bucket = 5  # default
                if opener_pos in ("UTG", "UTG+1", "MP"):
                    min_bucket = 6  # EP all-in = strong range
                elif opener_pos in ("SB", "BTN/SB"):
                    min_bucket = 4  # SB all-in = wider range

                if bucket >= min_bucket and ActionType.ALLIN in valid:
                    amount = player.current_bet + player.stack
                    return BotAction(
                        action=Action(type=ActionType.ALLIN, amount=amount),
                        reasoning=f"push/fold({effective_bb}bb): {hand_notation} bucket={bucket} in call range, jam",
                    )
                elif bucket < min_bucket:
                    logger.info(
                        "push/fold-gate: %s bucket=%d < min=%d vs %s, fold",
                        hand_notation, bucket, min_bucket, opener_pos,
                    )

        # EV-based push for marginal hands not in range
        # Only when we haven't raised yet and have < 12bb
        if not raises and effective_bb <= 12 and ActionType.ALLIN in valid:
            hole = player.hole_cards
            if hole and len(hole) >= 2:
                pct = board_hand_percentile((hole[0], hole[1]), ())
                # Use preflop equity as rough estimate
                equity_called = max(pct * 0.80, 0.15)  # tighter floor

                pot_bb = (state.small_blind + state.big_blind) / bb
                fe = self._estimate_fold_equity(state, player, effective_bb)

                ev = self._push_ev(
                    stack_bb=effective_bb,
                    pot_bb=pot_bb,
                    fold_equity=fe,
                    equity_when_called=equity_called,
                )

                # ICM adjustment: reduce EV near bubble
                icm_ctx = build_icm_context_from_state(state, self.seat)
                rp = compute_risk_premium(icm_ctx)
                ev_threshold = 0.5 + rp * 3.0  # bubble: need +1.4bb min

                if ev > ev_threshold:
                    amount = player.current_bet + player.stack
                    logger.info(
                        "push-ev: %s %dbb fe=%.0f%% eq=%.0f%% ev=%.1fbb -> push",
                        hand_notation, effective_bb,
                        fe * 100, equity_called * 100, ev,
                    )
                    return BotAction(
                        action=Action(type=ActionType.ALLIN, amount=amount),
                        reasoning=(
                            f"push-ev({effective_bb}bb): {hand_notation} "
                            f"ev={ev:.1f}bb fe={fe:.0%} eq={equity_called:.0%}"
                        ),
                    )

        # Not in range and EV negative
        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"push/fold({effective_bb}bb): {hand_notation} not in range, check",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"push/fold({effective_bb}bb): {hand_notation} not in range, fold",
        )

    # =================================================================
    # SB Open (limp/raise mixed strategy)
    # =================================================================

    def _sb_preflop_open(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
        is_short: bool = False,
    ) -> BotAction:
        """SB open: raise with 'open' color hands, limp with 'limp' color hands.

        SB uses a limp/raise mixed strategy at all stack depths.
        At <=15bb (is_short=True): open-raise hands push all-in instead.
        """
        bb = state.big_blind

        # 1. Check raise-opening hands (filter_action="open")
        raise_range = self._range_mgr.get_range(
            position=player.position,
            effective_bb=effective_bb,
            category="openraising",
            filter_action="open",
        )
        if hand_notation in raise_range:
            if is_short:
                # At <=15bb, open-raise -> all-in (3x + call 3bet = committed)
                if ActionType.ALLIN in valid:
                    amount = player.current_bet + player.stack
                    return BotAction(
                        action=Action(type=ActionType.ALLIN, amount=amount),
                        reasoning=f"sb-push({effective_bb}bb): {hand_notation} open-range, jam",
                    )
            else:
                if ActionType.RAISE in valid:
                    raise_to = self._open_raise_to(effective_bb, player.position, bb)
                    raise_to = self._clamp_raise(raise_to, state, player)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=raise_to),
                        reasoning=f"sb-raise: {hand_notation}, raise {raise_to} (3x)",
                    )

        # 2. Check limp hands (filter_action="limp")
        limp_range = self._range_mgr.get_range(
            position=player.position,
            effective_bb=effective_bb,
            category="openraising",
            filter_action="limp",
        )
        if hand_notation in limp_range:
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"sb-limp: {hand_notation}, limp in",
                )

        # 3. Not in any range -> fold
        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"sb-open: {hand_notation} not in range, check",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"sb-open: {hand_notation} not in range, fold",
        )

    # =================================================================
    # BB vs SB Limp (defending/BB vs SB Limp ranges)
    # =================================================================

    def _bb_vs_sb_limp(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
    ) -> BotAction:
        """BB facing SB limp: ISO raise or check behind using defending ranges."""
        bb = state.big_blind

        # Check ISO raise range (all non-check actions: raise/bluff/jam)
        iso_range = self._range_mgr.get_range(
            position="BB",
            effective_bb=effective_bb,
            category="defending",
            vs_position="SB",
            vs_action="limp",
            filter_action="iso_raise",
        )

        if hand_notation in iso_range:
            if ActionType.RAISE in valid:
                raise_to = self._bb_iso_raise_to(effective_bb, bb)
                raise_to = self._clamp_raise(raise_to, state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=raise_to),
                    reasoning=f"bb-vs-sb-limp: {hand_notation}, ISO raise {raise_to}",
                )
            if ActionType.ALLIN in valid and effective_bb <= 12:
                amount = player.current_bet + player.stack
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=amount),
                    reasoning=f"bb-vs-sb-limp: {hand_notation}, short stack jam",
                )

        # Check behind
        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"bb-vs-sb-limp: {hand_notation}, check behind",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"bb-vs-sb-limp: {hand_notation}, fold",
        )

    # =================================================================
    # Non-SB Open Raise
    # =================================================================

    def _preflop_open(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
    ) -> BotAction:
        """No raise yet (non-SB) -> check if hand is in openraising range."""
        bb = state.big_blind
        open_range = self._range_mgr.get_range(
            position=player.position,
            effective_bb=effective_bb,
            category="openraising",
        )

        if hand_notation in open_range:
            if ActionType.RAISE in valid:
                raise_to = self._open_raise_to(effective_bb, player.position, bb)
                raise_to = self._clamp_raise(raise_to, state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=raise_to),
                    reasoning=f"preflop-open: {hand_notation} in range, raise {raise_to}",
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"preflop-open: {hand_notation} in range, call",
                )

        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"preflop-open: {hand_notation} not in range, check",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"preflop-open: {hand_notation} not in range, fold",
        )

    # =================================================================
    # vs Single Raise (3bet / flat / squeeze / multiway / defend)
    # =================================================================

    def _preflop_vs_raise(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
        opener: dict, callers: list[dict],
    ) -> BotAction:
        """Facing a single raise -> check 3bet/flatting/defending/squeeze/multiway."""
        bb = state.big_blind
        opener_pos = opener.get("position")
        open_amount = opener.get("amount", state.current_bet)
        raise_size = self._estimate_raise_size(state)
        is_multiway = len(callers) >= 1

        # --- Squeeze: opener + caller(s), we 3bet ---
        if callers and opener_pos:
            caller_pos = callers[0].get("position")
            squeeze_range = self._range_mgr.get_range(
                position=player.position,
                effective_bb=effective_bb,
                category="squeezing",
                opener_position=opener_pos,
                caller_position=caller_pos,
            )
            if hand_notation in squeeze_range and ActionType.RAISE in valid:
                raise_to = self._squeeze_to(effective_bb, bb)
                raise_to = self._clamp_raise(raise_to, state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=raise_to),
                    reasoning=f"preflop-squeeze: {hand_notation}, raise {raise_to}",
                )

        # --- Multiway cold-call ---
        if is_multiway and opener_pos:
            caller_pos = callers[0].get("position") if callers else None
            mw_range = self._range_mgr.get_range(
                position=player.position,
                effective_bb=effective_bb,
                category="multiway",
                opener_position=opener_pos,
                caller_position=caller_pos,
                filter_action="call",
            )
            if hand_notation in mw_range and ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"preflop-multiway: {hand_notation}, call",
                )

        # --- 3betting + Flatting with weighted selection ---
        threeb_weights = self._range_mgr.get_range_weighted(
            position=player.position,
            effective_bb=effective_bb,
            category="3betting",
            vs_position=opener_pos,
            filter_action="raise",
        )
        flat_weights = self._range_mgr.get_range_weighted(
            position=player.position,
            effective_bb=effective_bb,
            category="flatting",
            vs_position=opener_pos,
            filter_action="call",
        )
        threeb_w = threeb_weights.get(hand_notation, 0.0)
        flat_w = flat_weights.get(hand_notation, 0.0)
        total_w = threeb_w + flat_w

        if total_w > 0:
            roll = random.random() * total_w
            if roll < threeb_w and ActionType.RAISE in valid:
                raise_to = self._threeb_to(
                    effective_bb, player.position, open_amount, bb,
                )
                raise_to = self._clamp_raise(raise_to, state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=raise_to),
                    reasoning=(
                        f"preflop-3bet: {hand_notation} vs {opener_pos}, "
                        f"raise {raise_to} (w={threeb_w:.0%}/{flat_w:.0%})"
                    ),
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=(
                        f"preflop-flat: {hand_notation} vs {opener_pos}, "
                        f"call (w={flat_w:.0%}/{threeb_w:.0%})"
                    ),
                )

        # --- Defending range (BB/SB) ---
        if player.position in ("BB", "SB"):
            def_range = self._range_mgr.get_range(
                position=player.position,
                effective_bb=effective_bb,
                category="defending",
                vs_position=opener_pos,
                raise_size=raise_size,
                is_multiway=is_multiway,
                filter_action="call",
            )
            if hand_notation in def_range and ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"preflop-defend: {hand_notation} vs {opener_pos} {raise_size:.1f}x, call",
                )

        # Not in any range -> fold
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"preflop-vs-raise: {hand_notation} not in any range, fold",
        )

    # =================================================================
    # vs 3bet (4bet / rejam / call / fold)
    # =================================================================

    @staticmethod
    def _clamp_raise(raise_to: int, state: GameState, player) -> int:
        """Clamp raise_to between min and max raise."""
        min_raise_to = state.current_bet + state.min_raise
        max_raise_to = player.current_bet + player.stack
        raise_to = max(raise_to, min_raise_to)
        raise_to = min(raise_to, max_raise_to)
        return raise_to

    def _preflop_vs_3bet(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
        threebettor: dict,
    ) -> BotAction:
        """Facing a 3bet -> check rejamming/4bet range, then calling range."""
        bb = state.big_blind
        threebettor_pos = threebettor.get("position")
        threeb_amount = threebettor.get("amount", state.current_bet)

        # Fix 4: Rejamming is a short-stack concept (≤35bb).
        # At deeper stacks, the range files contain stack-specific colors
        # (15bb/20bb/25bb/30bb) that shouldn't apply to 100bb play.
        rejam_range: list[str] = []
        if effective_bb <= 35:
            rejam_range = self._range_mgr.get_range(
                position=player.position,
                effective_bb=effective_bb,
                category="rejamming",
                vs_position=threebettor_pos,
            )
        if hand_notation in rejam_range:
            if ActionType.RAISE in valid:
                raise_to = self._fourbet_to(
                    effective_bb, player.position, threeb_amount, bb,
                )
                raise_to = self._clamp_raise(raise_to, state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=raise_to),
                    reasoning=f"preflop-rejam: {hand_notation} vs {threebettor_pos}, raise {raise_to}",
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"preflop-rejam: {hand_notation} vs {threebettor_pos}, call (can't raise)",
                )

        # Check 4bet range
        fourbet_range = self._range_mgr.get_range(
            position=player.position,
            effective_bb=effective_bb,
            category="4bet",
            vs_position=threebettor_pos,
            opener_position=player.position,
        )
        if hand_notation in fourbet_range:
            if ActionType.RAISE in valid:
                raise_to = self._fourbet_to(
                    effective_bb, player.position, threeb_amount, bb,
                )
                raise_to = self._clamp_raise(raise_to, state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=raise_to),
                    reasoning=f"preflop-4bet: {hand_notation} vs {threebettor_pos}, raise {raise_to}",
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"preflop-4bet: {hand_notation} vs {threebettor_pos}, call (can't raise)",
                )

        # Check calling 3bet range
        call_range = self._range_mgr.get_range(
            position=player.position,
            effective_bb=effective_bb,
            category="calling_rejams",
            vs_position=threebettor_pos,
        )
        if hand_notation in call_range and ActionType.CALL in valid:
            return BotAction(
                action=Action(type=ActionType.CALL),
                reasoning=f"preflop-call-3bet: {hand_notation} vs {threebettor_pos}",
            )

        # Also check openraising range for call-vs-3bet colors (weighted)
        open_call_w = self._range_mgr.get_range_weighted(
            position=player.position,
            effective_bb=effective_bb,
            category="openraising",
            filter_action="call",
        )
        w = open_call_w.get(hand_notation, 0.0)
        if w > 0 and ActionType.CALL in valid:
            if w >= 1.0 or random.random() < w:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"preflop-call-3bet(open): {hand_notation} vs {threebettor_pos} (w={w:.0%})",
                )

        # Not in range -> fold
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"preflop-vs-3bet: {hand_notation} not in any range, fold",
        )

    # =================================================================
    # vs 4bet+
    # =================================================================

    def _preflop_vs_4bet(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
    ) -> BotAction:
        """Facing 4bet+ -> continue with premium/strong hands.

        Very deep (200bb+): only AA 5-bets. KK/QQ/AK call.
        Deep stacks (100-200bb): AA/KK 5-bet small, never jam.
        Mid-deep (40-100bb): 5-bet to ~2.5x the 4bet, jam if committed.
        Mid stacks (25-40bb): jam with AA/KK.
        Short stacks (<=25bb): widen jam range.
        """
        jam_hands = {"AA", "KK"}
        # Stack-depth dependent calling range vs 4bet
        if effective_bb > 100:
            call_hands = {"QQ", "AKs"}  # deep: drop JJ, AKo
        elif effective_bb > 60:
            call_hands = {"QQ", "JJ", "AKs"}  # mid-deep: drop AKo
        else:
            call_hands = {"QQ", "JJ", "AKs", "AKo"}

        four_bet_size = state.current_bet  # the 4-bet amount in chips

        if hand_notation in jam_hands:
            if effective_bb > 200:
                # Extremely deep: no preflop jamming, ever.
                # AA: 5-bet small. KK: just call.
                if hand_notation == "AA" and ActionType.RAISE in valid:
                    five_bet = int(four_bet_size * 2.2)
                    min_raise_to = state.current_bet + state.min_raise
                    max_raise_to = player.current_bet + player.stack
                    five_bet = max(five_bet, min_raise_to)
                    # Cap at 15% of stack — keep pot manageable
                    stack_cap = int(max_raise_to * 0.15)
                    five_bet = min(five_bet, stack_cap, max_raise_to)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=five_bet),
                        reasoning=f"preflop-vs-4bet: AA 5bet {five_bet} ({effective_bb}bb very deep)",
                    )
                # KK at 200bb+: just call, don't escalate
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"preflop-vs-4bet: {hand_notation} call ({effective_bb}bb very deep)",
                    )
            elif effective_bb > 100:
                # Very deep: 5-bet small, never jam
                five_bet = int(four_bet_size * 2.3)
                min_raise_to = state.current_bet + state.min_raise
                max_raise_to = player.current_bet + player.stack
                five_bet = max(five_bet, min_raise_to)
                # Cap at 25% of stack
                stack_cap = int(max_raise_to * 0.25)
                five_bet = min(five_bet, stack_cap, max_raise_to)

                if ActionType.RAISE in valid:
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=five_bet),
                        reasoning=f"preflop-vs-4bet: {hand_notation} 5bet {five_bet} ({effective_bb}bb deep, capped)",
                    )
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"preflop-vs-4bet: {hand_notation} call(deep, raise n/a)",
                    )
            elif effective_bb > 40:
                # Mid-deep: 5-bet to ~2.5x the 4bet, jam if committed
                five_bet = int(four_bet_size * 2.5)
                min_raise_to = state.current_bet + state.min_raise
                max_raise_to = player.current_bet + player.stack
                five_bet = max(five_bet, min_raise_to)

                # If 5-bet would be >60% of stack, just jam
                if five_bet >= max_raise_to * 0.6:
                    if ActionType.ALLIN in valid:
                        return BotAction(
                            action=Action(type=ActionType.ALLIN, amount=max_raise_to),
                            reasoning=f"preflop-vs-4bet: {hand_notation} 5bet-jam(commit) {effective_bb}bb",
                        )
                elif ActionType.RAISE in valid:
                    five_bet = min(five_bet, max_raise_to)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=five_bet),
                        reasoning=f"preflop-vs-4bet: {hand_notation} 5bet {five_bet} ({effective_bb}bb deep)",
                    )
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"preflop-vs-4bet: {hand_notation} call(deep, raise n/a)",
                    )
            else:
                # Mid stacks: jam
                if ActionType.ALLIN in valid:
                    amount = player.current_bet + player.stack
                    return BotAction(
                        action=Action(type=ActionType.ALLIN, amount=amount),
                        reasoning=f"preflop-vs-4bet: {hand_notation} jam {effective_bb}bb",
                    )
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"preflop-vs-4bet: {hand_notation} call(jam n/a)",
                    )

        if hand_notation in call_hands:
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"preflop-vs-4bet: {hand_notation} call",
                )

        # Short stacks (<=25bb): widen jam range
        if effective_bb <= 25:
            short_jam = {"QQ", "JJ", "AKs", "AKo", "TT"}
            if hand_notation in short_jam and ActionType.ALLIN in valid:
                amount = player.current_bet + player.stack
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=amount),
                    reasoning=f"preflop-vs-4bet: {hand_notation} short-jam {effective_bb}bb",
                )

        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"preflop-vs-4bet: {hand_notation} fold",
        )

    # =================================================================
    # Heads-Up preflop
    # =================================================================

    def _preflop_hu(
        self, state: GameState, valid: list[ActionType],
        player, hand_notation: str, effective_bb: int,
        raises: list[dict], callers: list[dict],
    ) -> BotAction:
        """Heads-Up preflop: use HU-specific ranges from RYE.

        05_HU has ranges for:
          SB (IP):  2x open (25-35bb), 2.2x (35-50bb), 2.5x (50bb+)
          BB (OOP): 3bet 3.5x-4x of open raise
        """
        bb = state.big_blind
        raise_count = len(raises)

        # Determine if opponent limped (SB completed instead of raising)
        vs_action = None
        if state.current_bet <= state.big_blind and player.position == "BB":
            vs_action = "limp"
        elif state.current_bet > state.big_blind:
            vs_action = "raise"

        # Push/fold at <=15bb in HU
        if effective_bb <= 15:
            return self._push_fold_decision(
                state, valid, player, hand_notation, effective_bb, raises,
            )

        # Try HU-specific ranges
        hu_range = self._range_mgr.get_range(
            position=player.position,
            effective_bb=effective_bb,
            category="hu",
            vs_action=vs_action,
            num_players=2,
        )

        if hu_range and hand_notation in hu_range:
            if raise_count == 0:
                pos = player.position.upper()
                if pos in ("SB", "BTN", "BTN/SB"):
                    if ActionType.RAISE in valid:
                        raise_to = self._hu_open_to(effective_bb, bb)
                        raise_to = self._clamp_raise(raise_to, state, player)
                        return BotAction(
                            action=Action(type=ActionType.RAISE, amount=raise_to),
                            reasoning=f"hu-sb-open: {hand_notation}, raise {raise_to}",
                        )
                else:
                    # BB facing limp: raise or check
                    if ActionType.RAISE in valid:
                        raise_to = self._bb_iso_raise_to(effective_bb, bb)
                        raise_to = self._clamp_raise(raise_to, state, player)
                        return BotAction(
                            action=Action(type=ActionType.RAISE, amount=raise_to),
                            reasoning=f"hu-bb-vs-limp: {hand_notation}, raise {raise_to}",
                        )
                    if ActionType.CHECK in valid:
                        return BotAction(
                            action=Action(type=ActionType.CHECK),
                            reasoning=f"hu-bb-vs-limp: {hand_notation}, check",
                        )
            elif raise_count == 1:
                # Facing raise in HU -> 3bet or call
                open_amount = raises[0].get("amount", state.current_bet)
                if ActionType.RAISE in valid:
                    raise_to = self._hu_3bet_to(effective_bb, open_amount)
                    raise_to = self._clamp_raise(raise_to, state, player)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=raise_to),
                        reasoning=f"hu-3bet: {hand_notation}, raise {raise_to}",
                    )
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"hu: {hand_notation} in HU range, call",
                    )
            else:
                # Facing 3bet+ in HU -> call with range hands
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"hu-vs-3bet: {hand_notation} in range, call",
                    )

        # Not in HU range -> check/fold
        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"hu: {hand_notation} not in range, check",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"hu: {hand_notation} not in range, fold",
        )

    # =================================================================
    # Postflop solver decision
    # =================================================================

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player,
    ) -> BotAction:
        """Postflop: load opponent range, build subgame, run DCFR solver."""
        # Reset bluff tracking per hand
        hand_num = getattr(state, "hand_number", 0)
        if hand_num != self._last_bluff_hand:
            self._bluff_streets = set()
            self._last_bluff_hand = hand_num

        opp = self._find_primary_opponent(state)
        if opp is None:
            return self._fallback_decision(state, valid, hole, player)

        # Compute effective BB
        effective_stack = min(
            player.stack + player.current_bet,
            opp.stack + opp.current_bet,
        )
        effective_bb = max(effective_stack // state.big_blind, 1)

        # === Fix 1: Escalation guard ===
        # When facing a re-raise with a weak hand, don't escalate further.
        # Detects if we already bet/raised this street and opponent re-raised.
        escalation_action = self._escalation_guard(
            state, valid, hole, player, opp,
        )
        if escalation_action is not None:
            return escalation_action

        # === Facing all-in postflop guard ===
        # When opponent is all-in, require stronger hand to call
        allin_guard = self._facing_allin_postflop_guard(
            state, valid, hole, player, opp,
        )
        if allin_guard is not None:
            return allin_guard

        # === Deep-stack pot control ===
        # When very deep-stacked, prevent medium hands from building huge pots
        pot_ctrl = self._deep_stack_pot_control(
            state, valid, hole, player, opp,
        )
        if pot_ctrl is not None:
            return pot_ctrl

        # Load opponent's preflop range for postflop solving
        preflop_actions = self._reconstruct_preflop_actions(state, opp.seat)
        category = RangeManager.infer_category(opp.position, preflop_actions)

        # Determine vs_position: who the opponent is playing against
        vs_pos = None
        if category in ("flatting", "3betting"):
            # Find the first raiser the opponent acted against
            for pos, action in preflop_actions:
                if action == "raise" and pos != opp.position:
                    vs_pos = pos
                    break
            if vs_pos is None:
                vs_pos = player.position  # fallback to bot's position

        # Detect limped pot (SB limped, BB checked)
        is_limped_pot = self._is_limped_pot(state)

        opp_hands: list[str] = []

        if is_limped_pot and opp.position == "BB":
            # BB in limped pot → defending vs SB limp (very wide range)
            opp_hands = self._range_mgr.get_range(
                position="BB",
                effective_bb=effective_bb,
                category="defending",
                vs_position="SB",
                vs_action="limp",
            )
        elif is_limped_pot and opp.position == "SB":
            # SB who limped → SB openraising limp range
            opp_hands = self._range_mgr.get_range(
                position="SB",
                effective_bb=effective_bb,
                category="openraising",
                filter_action="limp",
            )

        if not opp_hands:
            opp_hands = self._range_mgr.get_range(
                position=opp.position,
                effective_bb=effective_bb,
                category=category,
                vs_position=vs_pos,
            )
            if opp_hands:
                logger.debug(
                    "CFR2Bot: loaded %s range for %s (%d hands, vs=%s)",
                    category, opp.position, len(opp_hands), vs_pos,
                )

        if not opp_hands:
            opp_hands = self._range_mgr.get_range(
                position=opp.position,
                effective_bb=effective_bb,
                category="openraising",
            )
            if opp_hands:
                logger.debug(
                    "CFR2Bot: fallback to openraising range for %s (%d hands)",
                    opp.position, len(opp_hands),
                )

        if not opp_hands:
            logger.info(
                "CFR2Bot: no range for %s (cat=%s, ebb=%d, limped=%s), using fallback",
                opp.position, category, effective_bb, is_limped_pot,
            )
            return self._fallback_decision(state, valid, hole, player)

        # Expand to combos + dead card removal
        dead_cards: set[Card] = set(hole) | set(state.community_cards)
        opp_combos = RangeManager.expand_to_combos(opp_hands, dead_cards)

        if len(opp_combos) < 3:
            logger.debug("CFR2Bot: too few combos (%d), fallback", len(opp_combos))
            return self._fallback_decision(state, valid, hole, player, opp_combos)

        # Build subgame tree
        bot_stack = player.stack
        opp_stack_val = opp.stack
        pot = sum(p.amount for p in state.pots)
        current_bet = state.current_bet
        bot_bet = player.current_bet
        opp_bet = opp.current_bet
        bot_is_ip = self._is_in_position(state, self.seat, opp.seat)

        # Only include all-in in subgame tree when SPR is low (< 2)
        effective_pot = pot + bot_bet + opp_bet
        spr = min(bot_stack, opp_stack_val) / max(effective_pot, 1)
        include_allin = spr < 2

        # ICM restraint: suppress all-in when deep-stacked post-registration
        icm_ctx = self._build_icm_ctx(state)
        hand_bucket = classify_hand(
            (hole[0], hole[1]), list(state.community_cards),
        )
        if icm_should_avoid_allin(icm_ctx, hand_bucket):
            include_allin = False

        # --- Pre-solve cache lookup ---
        presolve_action = self._try_presolve_lookup(
            state, valid, hole, player, bot_is_ip, opp_bet, bot_bet, spr,
        )
        if presolve_action is not None:
            return presolve_action

        # --- C-bet engine (PFA on flop, theory-based) ---
        cbet_action = self._cbet_decision(
            state, valid, hole, player, opp, bot_is_ip, opp_bet, bot_bet, spr,
        )
        if cbet_action is not None:
            return cbet_action

        # --- Check-raise engine (OOP defender on flop/turn) ---
        cr_action = self._check_raise_decision(
            state, valid, hole, player, opp, bot_is_ip, opp_bet, bot_bet, spr,
        )
        if cr_action is not None:
            return cr_action

        # --- Donk bet engine (OOP cold-caller bets into PFA) ---
        donk_action = self._donk_bet_decision(
            state, valid, hole, player, opp, bot_is_ip, opp_bet, bot_bet, spr,
        )
        if donk_action is not None:
            return donk_action

        # --- Float/probe engine (IP cold-caller probes after check) ---
        float_action = self._float_decision(
            state, valid, hole, player, opp, bot_is_ip, opp_bet, bot_bet, spr,
        )
        if float_action is not None:
            return float_action

        # Street-aware tree: river is cheap (exact eval), flop/turn need
        # small trees because MC leaf evaluation is expensive in Python
        if state.street == Street.RIVER:
            raise_fracs = (0.5, 1.0, 2.0)  # 3 lines: merged/standard/polar
            max_raises = 2
        elif state.street == Street.TURN:
            raise_fracs = (0.5, 1.0)        # 2 lines
            max_raises = 1                   # bet/call/fold only (no re-raise)
        else:  # FLOP
            raise_fracs = (0.5, 1.0)        # 2 lines
            max_raises = 1

        # Deep-stack sizing reduction for solver tree
        # When very deep, use smaller bet sizes to keep pot manageable
        solver_stack_bb = bot_stack / max(state.big_blind, 1)
        if solver_stack_bb >= 200:
            raise_fracs = tuple(f * 0.60 for f in raise_fracs)
        elif solver_stack_bb >= 100:
            raise_fracs = tuple(f * 0.75 for f in raise_fracs)

        # ICM: further restrict all-in in solver tree
        solver_include_allin = include_allin or spr < 3
        if icm_should_avoid_allin(icm_ctx, hand_bucket):
            solver_include_allin = spr < 1.5  # only when truly pot-committed

        sg_config = SubgameConfig(
            depth_limit=self._depth_limit,
            max_raises_per_street=max_raises,
            raise_fractions=raise_fracs,
            include_allin=solver_include_allin,
        )

        tree = build_subgame(
            bot_stack=bot_stack,
            opp_stack=opp_stack_val,
            pot=pot,
            current_bet=current_bet,
            bot_bet=bot_bet,
            opp_bet=opp_bet,
            current_street=state.street,
            bot_is_ip=bot_is_ip,
            config=sg_config,
        )

        nodes = count_nodes(tree)
        logger.debug("CFR2Bot: subgame has %d nodes", nodes)

        # Solve — street-aware config.
        # Key insight: small trees iterate fast, so we can afford more
        # combos for accurate equity. Large trees need fewer combos.
        if state.street == Street.RIVER:
            eq_samples, max_combos = 1, 60   # exact eval, no MC needed
        elif state.street == Street.TURN:
            eq_samples = 5
            max_combos = 40 if nodes < 50 else 15
        else:  # FLOP
            eq_samples = 5
            max_combos = 30 if nodes < 50 else 10

        solver_config = SolverConfig(
            max_iterations=self._max_iterations,
            min_iterations=10,
            equity_samples=eq_samples,
            max_opp_combos=max_combos,
        )

        solver = RealtimeSolver(
            tree=tree,
            bot_hole=(hole[0], hole[1]),
            opp_combos=opp_combos,
            community=state.community_cards,
            config=solver_config,
        )

        time_mult = _STREET_TIME_MULT.get(state.street, 1.0)
        budget = self._solve_time * time_mult
        iterations = solver.solve(time_budget_sec=budget)

        # Extract strategy and sample action
        if iterations < solver_config.min_iterations:
            logger.debug(
                "CFR2Bot: only %d iterations, fallback", iterations,
            )
            return self._fallback_decision(state, valid, hole, player, opp_combos)

        root_strategy = solver.get_root_strategy()
        if not root_strategy or not tree.actions:
            logger.debug("CFR2Bot: no root strategy, fallback")
            return self._fallback_decision(state, valid, hole, player, opp_combos)

        # Sanity check: solver with noisy equity can produce extreme
        # strategies (100% raise with air). Cross-check with hand
        # percentile and override if clearly inconsistent.
        action_idx = self._sample_action(root_strategy)
        sg_action = tree.actions[action_idx]

        if sg_action.label in (
            SubgameActionLabel.RAISE_HALF,
            SubgameActionLabel.RAISE_POT,
            SubgameActionLabel.RAISE_2X,
            SubgameActionLabel.ALLIN,
        ):
            # Solver wants to raise/allin — verify hand isn't garbage
            pct = range_hand_percentile(
                (hole[0], hole[1]), state.community_cards, opp_combos,
            )
            raise_prob = sum(
                p for a, p in zip(tree.actions, root_strategy)
                if a.label in (
                    SubgameActionLabel.RAISE_HALF,
                    SubgameActionLabel.RAISE_POT,
                    SubgameActionLabel.RAISE_2X,
                    SubgameActionLabel.ALLIN,
                )
            )
            # If hand is bottom 35% but solver says 80%+ raise, override
            if pct < 0.35 and raise_prob > 0.80:
                logger.info(
                    "cfr2-sanity: pct=%.2f but solver raise=%.0f%%, "
                    "overriding to fallback",
                    pct, raise_prob * 100,
                )
                return self._fallback_decision(
                    state, valid, hole, player, opp_combos,
                )

        # ICM override: downgrade all-in to raise/call when ICM says no
        if sg_action.label == SubgameActionLabel.ALLIN:
            if icm_should_avoid_allin(icm_ctx, hand_bucket):
                logger.info(
                    "icm-override: solver wants allin but ICM blocks "
                    "(bb=%.0f, bucket=%d, reg_open=%s)",
                    icm_ctx.stack_in_bb, hand_bucket,
                    icm_ctx.registration_open,
                )
                # Downgrade: use raise if available, else call
                if ActionType.RAISE in valid:
                    amount = self._calc_raise_merged(state, player)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=amount),
                        reasoning=f"icm-override: allin→raise bucket={hand_bucket}",
                    )
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"icm-override: allin→call bucket={hand_bucket}",
                    )

        # Deep-stack all-in gate: block flop/turn all-in with non-MONSTER
        # at 80bb+. Observed pattern: bot raises → gets re-raised → all-in
        # with just a pair, losing entire deep stack.
        if sg_action.label == SubgameActionLabel.ALLIN:
            allin_stack_bb = player.stack / max(state.big_blind, 1)
            if allin_stack_bb >= 80 and hand_bucket < 4:
                # Check pot commitment
                total_invested = (player.current_bet +
                                  sum(p.amount for p in state.pots) / max(
                                      sum(1 for ps in state.seats
                                          if not ps.is_eliminated and
                                          (ps.is_active or ps.is_allin)), 2))
                commit_ratio = total_invested / max(
                    player.stack + player.current_bet, 1)

                if commit_ratio < 0.50:  # not pot-committed
                    logger.info(
                        "deepstack-allin-gate: blocking allin at %.0fbb, "
                        "bucket=%d, street=%s, commit=%.0f%%",
                        allin_stack_bb, hand_bucket,
                        state.street.value, commit_ratio * 100,
                    )
                    # Downgrade to raise or call
                    if ActionType.RAISE in valid:
                        amount = self._calc_raise_merged(state, player)
                        # Cap raise at 25% of total stack
                        cap = int((player.stack + player.current_bet) * 0.25)
                        amount = min(amount, cap)
                        min_raise_to = state.current_bet + state.min_raise
                        amount = max(amount, min_raise_to)
                        return BotAction(
                            action=Action(type=ActionType.RAISE, amount=amount),
                            reasoning=(
                                f"deepstack-allin-gate: allin→raise at "
                                f"{allin_stack_bb:.0f}bb, bucket={hand_bucket}"
                            ),
                        )
                    if ActionType.CALL in valid:
                        return BotAction(
                            action=Action(type=ActionType.CALL),
                            reasoning=(
                                f"deepstack-allin-gate: allin→call at "
                                f"{allin_stack_bb:.0f}bb, bucket={hand_bucket}"
                            ),
                        )

        concrete = self._convert_action(sg_action, state, player, valid)

        # Classify the sizing line for logging
        sizing_desc = sg_action.label.name
        if sg_action.label == SubgameActionLabel.RAISE_HALF:
            sizing_desc = "merged(0.5x)"
        elif sg_action.label == SubgameActionLabel.RAISE_POT:
            sizing_desc = "standard(1.0x)"
        elif sg_action.label == SubgameActionLabel.RAISE_2X:
            sizing_desc = "polar(2.0x)"

        strategy_str = "/".join(f"{p:.0%}" for p in root_strategy)
        logger.info(
            "cfr2-solved: %dit %dnodes opp=%s(%dcombos) "
            "sizing=%s strategy=[%s] amount=%s",
            iterations, nodes, opp.position, len(opp_combos),
            sizing_desc, strategy_str, concrete.amount,
        )

        return BotAction(
            action=concrete,
            reasoning=(
                f"cfr2-solved: {iterations}it, {nodes}nodes, "
                f"opp={opp.position}({len(opp_combos)}combos), "
                f"sizing={sizing_desc}, strat=[{strategy_str}]"
            ),
        )

    # =================================================================
    # Pot type detection
    # =================================================================

    def _is_limped_pot(self, state: GameState) -> bool:
        """Detect if this is a limped pot (no preflop raises)."""
        history = self._get_action_history()
        preflop = [a for a in history if a.get("street") == "preflop"]
        if not preflop:
            # Estimate from pot size: limped pot ≈ 2 BB
            total_in_pot = sum(p.amount for p in state.pots)
            return total_in_pot <= state.big_blind * 3
        return not any(
            a["action_type"] in ("raise", "allin") for a in preflop
        )

    def _is_pfa(self, state: GameState) -> bool:
        """Check if this bot was the last preflop raiser (PFA)."""
        history = self._get_action_history()
        preflop = [a for a in history if a.get("street") == "preflop"]
        last_raiser_seat = None
        for a in preflop:
            if a["action_type"] in ("raise", "allin"):
                last_raiser_seat = a["seat_number"]
        return last_raiser_seat == self.seat

    def _is_3bet_pot(self, state: GameState) -> bool:
        """Check if this is a 3bet+ pot (2+ preflop raises)."""
        history = self._get_action_history()
        preflop = [a for a in history if a.get("street") == "preflop"]
        raise_count = sum(
            1 for a in preflop if a["action_type"] in ("raise", "allin")
        )
        return raise_count >= 2

    def _build_icm_ctx(self, state: GameState) -> "ICMContext":
        """Build ICM context with registration and starting chips info."""
        return build_icm_context_from_state(
            state, self.seat,
            registration_open=self._registration_open,
            starting_chips=self._starting_chips,
        )

    # =================================================================
    # Escalation guard (Fix 1)
    # =================================================================

    def _escalation_guard(
        self,
        state: GameState,
        valid: list[ActionType],
        hole: tuple,
        player,
        opp,
    ) -> BotAction | None:
        """Prevent weak hands from escalating into huge pots.

        When facing a re-raise (we already bet/raised this street, opponent
        raised back), weak hands should fold or call — never re-raise.
        Prevents the cascade: bet → opponent raise → re-raise → all-in
        with bottom pair or air.
        """
        to_call = state.current_bet - player.current_bet
        if to_call <= 0:
            return None  # not facing a bet/raise

        # Check if WE already raised this street (escalation scenario)
        history = self._get_action_history()
        street_name = state.street.value
        my_street_actions = [
            a for a in history
            if a.get("street") == street_name and a["seat_number"] == self.seat
        ]
        my_raises = [a for a in my_street_actions if a["action_type"] in ("raise", "allin")]

        if not my_raises:
            return None  # we haven't raised yet — no escalation problem

        # We raised and got re-raised. Evaluate hand strength.
        hc = classify_hand_draws(
            (hole[0], hole[1]), list(state.community_cards),
        )
        hand_bucket = classify_hand(
            (hole[0], hole[1]), list(state.community_cards),
        )

        # Pot commitment calculation
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        pot_with_call = pot_total + street_bets + to_call
        stack_commit_pct = to_call / max(player.stack, 1)

        # Stack depth in big blinds
        stack_bb = player.stack / max(state.big_blind, 1)

        # Sets and true two-pair (from hole cards): always continue
        if hc.made_hand == "set":
            return None
        if hc.made_hand == "two_pair" and hand_bucket >= 3:
            return None

        # Board trips correction: when board has 3+ of same rank,
        # classify_hand_draws may return "high_card" even though
        # everyone has trips.  Use percentile-based bucket instead.
        if hc.made_hand == "high_card" and hand_bucket >= 2:
            board_ranks = [c.rank for c in state.community_cards]
            from collections import Counter as _Counter
            if any(cnt >= 3 for cnt in _Counter(board_ranks).values()):
                # Board has trips: trust the bucket (percentile-based)
                # Treat as equivalent to the bucket's made hand level
                if hand_bucket >= 3:
                    # Strong kicker on board trips → treat as strong
                    if stack_bb < 80:
                        return None
                    # Deep: cap at call (same as STRONG)
                    if stack_commit_pct < 0.30 and ActionType.CALL in valid:
                        return BotAction(
                            action=Action(type=ActionType.CALL),
                            reasoning=(
                                f"escalation-guard: board-trips bucket={hand_bucket}, "
                                f"call-only at {stack_bb:.0f}bb"
                            ),
                        )
                    return None
                # bucket 2 with board trips: call small, fold large
                if stack_commit_pct < 0.15 and ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=(
                            f"escalation-guard: board-trips weak kicker, "
                            f"call at {stack_bb:.0f}bb"
                        ),
                    )
                if ActionType.FOLD in valid:
                    return BotAction(
                        action=Action(type=ActionType.FOLD),
                        reasoning=(
                            f"escalation-guard: board-trips weak kicker, "
                            f"fold commit={stack_commit_pct:.0%}"
                        ),
                    )

        # MONSTER (bucket 4): always continue
        if hand_bucket >= 4:
            return None

        # STRONG hands (bucket 3): cap at call when deep-stacked
        if hand_bucket >= 3:
            # Shallow stacks (< 80bb): play freely
            if stack_bb < 80:
                return None
            # 80-150bb: call only when facing re-raise (no re-escalation)
            if stack_bb < 150:
                if stack_commit_pct < 0.40 and ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=(
                            f"escalation-guard: strong hand at {stack_bb:.0f}bb, "
                            f"call-only vs re-raise, commit={stack_commit_pct:.0%}"
                        ),
                    )
                return None  # pot-committed, continue
            # 150bb+: always cap at call (unless pot-committed)
            if stack_commit_pct < 0.30 and ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=(
                        f"escalation-guard: strong hand at {stack_bb:.0f}bb, "
                        f"call-cap vs re-raise, commit={stack_commit_pct:.0%}"
                    ),
                )
            return None

        # Overpair: can call but not re-raise
        if hc.made_hand == "overpair":
            if ActionType.CALL in valid:
                logger.info(
                    "escalation-guard: overpair call (no re-raise) to_call=%d",
                    to_call,
                )
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"escalation-guard: overpair call-only, to_call={to_call}",
                )
            return None

        # Top pair: call if pot odds OK, else fold
        if hc.made_hand == "top_pair":
            pot_odds = to_call / max(pot_with_call, 1)
            if pot_odds < 0.35 and ActionType.CALL in valid:
                logger.info(
                    "escalation-guard: top_pair call odds=%.2f", pot_odds,
                )
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"escalation-guard: top_pair call odds={pot_odds:.2f}",
                )
            return BotAction(
                action=Action(type=ActionType.FOLD),
                reasoning=f"escalation-guard: top_pair fold, pot_odds={pot_odds:.2f}",
            )

        # Weak hands (mid_pair, low_pair, high_card, draws without pair):
        # fold if re-raise is large, call small re-raises with draws
        if hc.has_strong_draw and stack_commit_pct < 0.25:
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"escalation-guard: draw call, commit={stack_commit_pct:.0%}",
                )

        # Default: fold weak hands facing re-raise
        logger.info(
            "escalation-guard: %s bucket=%d fold (re-raise, commit=%.0f%%)",
            hc.made_hand, hand_bucket, stack_commit_pct * 100,
        )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=(
                f"escalation-guard: {hc.made_hand} bucket={hand_bucket} "
                f"fold, commit={stack_commit_pct:.0%}"
            ),
        )

    def _facing_allin_postflop_guard(
        self,
        state: GameState,
        valid: list[ActionType],
        hole: tuple,
        player,
        opp,
    ) -> BotAction | None:
        """Prevent calling opponent's postflop all-in with weak hands.

        When the opponent is all-in, the call decision is for the entire
        remaining stack (or a large portion). Require stronger hand
        than normal to justify the call.
        """
        if not opp.is_allin:
            return None

        to_call = state.current_bet - player.current_bet
        if to_call <= 0:
            return None

        hand_bucket = classify_hand(
            (hole[0], hole[1]), list(state.community_cards),
        )

        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        pot_with_call = pot_total + street_bets + to_call
        pot_odds = to_call / max(pot_with_call, 1)

        # Hand equity estimate (board percentile)
        pct = board_hand_percentile(
            (hole[0], hole[1]), state.community_cards,
        )

        # ICM adjustment
        icm_ctx = self._build_icm_ctx(state)
        rp = compute_risk_premium(icm_ctx)

        # Required equity: pot odds + ICM premium + safety margin
        required_equity = pot_odds + rp * 0.3 + 0.05

        # How much of our stack is this call?
        call_fraction = to_call / max(player.stack, 1)
        if call_fraction > 0.5:
            required_equity += 0.08  # 50%+ of stack → extra margin
        if call_fraction > 0.75:
            required_equity += 0.07  # 75%+ of stack → even more

        # Minimum hand bucket based on call size
        min_bucket = 2  # MEDIUM
        if call_fraction > 0.5:
            min_bucket = 3  # STRONG required for big calls

        if hand_bucket < min_bucket or pct < required_equity:
            logger.info(
                "allin-postflop-guard: bucket=%d pct=%.2f < req=%.2f "
                "call_frac=%.0f%% min_bucket=%d → fold",
                hand_bucket, pct, required_equity,
                call_fraction * 100, min_bucket,
            )
            if ActionType.FOLD in valid:
                return BotAction(
                    action=Action(type=ActionType.FOLD),
                    reasoning=(
                        f"allin-guard: bucket={hand_bucket} pct={pct:.2f} "
                        f"< req={required_equity:.2f}, fold"
                    ),
                )

        return None  # hand is strong enough → proceed normally

    def _deep_stack_pot_control(
        self,
        state: GameState,
        valid: list[ActionType],
        hole: tuple,
        player,
        opp,
    ) -> BotAction | None:
        """Prevent non-premium hands from building huge pots when deep.

        When effective stacks are deep (50bb+), pots can easily grow
        beyond control through standard raise sizing. This guard:
        1. Forces check/call lines when pot is large relative to hand strength
        2. Prevents multi-street aggression with medium holdings at deep stacks
        3. Scales restrictions with stack depth (deeper = more cautious)

        Based on observed bust patterns: ~40% of busts happen with 50bb+ stacks,
        mostly from multi-street aggression with pairs/two-pair.
        """
        stack_bb = player.stack / max(state.big_blind, 1)
        if stack_bb < 50:
            return None  # only applies to deep stacks

        hand_bucket = classify_hand(
            (hole[0], hole[1]), list(state.community_cards),
        )

        # MONSTER (bucket 4) always plays freely
        if hand_bucket >= 4:
            return None

        # STRONG (bucket 3): restrict at deep stacks (100bb+)
        if hand_bucket >= 3 and stack_bb < 100:
            return None

        to_call = state.current_bet - player.current_bet
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        total_pot = pot_total + street_bets
        total_stack = player.stack + player.current_bet
        pot_to_stack = total_pot / max(total_stack, 1)

        # --- How much have WE already invested in this hand? ---
        # If we've already bet/raised, we're building the pot ourselves
        history = self._get_action_history()
        street_name = state.street.value
        my_hand_raises = sum(
            1 for a in history
            if a["seat_number"] == self.seat
            and a["action_type"] in ("raise", "allin")
        )

        # === STRONG hand (bucket 3) at deep stacks (100bb+) ===
        if hand_bucket == 3:
            # Pot threshold scales with stack depth
            pot_thresh = 0.15 if stack_bb >= 200 else (0.25 if stack_bb >= 150 else 0.35)

            if pot_to_stack > pot_thresh:
                if to_call > 0:
                    call_fraction = to_call / max(total_stack, 1)
                    # Small-medium call: cap at call
                    if call_fraction < 0.20 and ActionType.CALL in valid:
                        return BotAction(
                            action=Action(type=ActionType.CALL),
                            reasoning=(
                                f"pot-control: strong hand at {stack_bb:.0f}bb, "
                                f"pot={pot_to_stack:.0%}, call only"
                            ),
                        )
                    # Large call at 200bb+: fold medium-strong hands
                    if stack_bb >= 200 and call_fraction > 0.25:
                        if ActionType.FOLD in valid:
                            return BotAction(
                                action=Action(type=ActionType.FOLD),
                                reasoning=(
                                    f"pot-control: strong hand at {stack_bb:.0f}bb, "
                                    f"pot={pot_to_stack:.0%}, call={call_fraction:.0%}, fold"
                                ),
                            )
                elif ActionType.CHECK in valid and state.street != Street.FLOP:
                    return BotAction(
                        action=Action(type=ActionType.CHECK),
                        reasoning=(
                            f"pot-control: strong hand at {stack_bb:.0f}bb, "
                            f"pot={pot_to_stack:.0%}, check {state.street.value}"
                        ),
                    )

            # Multi-street aggression: cap raises with strong hands too
            if my_hand_raises >= 2 and stack_bb >= 150:
                if ActionType.CHECK in valid:
                    return BotAction(
                        action=Action(type=ActionType.CHECK),
                        reasoning=(
                            f"pot-control: strong hand, "
                            f"already raised {my_hand_raises}x, check"
                        ),
                    )

        # === MEDIUM hand (bucket 2) ===
        if hand_bucket == 2:
            # Dynamic pot threshold based on stack depth
            pot_thresh = 0.15 if stack_bb >= 150 else (0.20 if stack_bb >= 100 else 0.30)

            if pot_to_stack > pot_thresh:
                if to_call > 0:
                    call_fraction = to_call / max(total_stack, 1)
                    if call_fraction < 0.15:
                        if ActionType.CALL in valid:
                            return BotAction(
                                action=Action(type=ActionType.CALL),
                                reasoning=(
                                    f"pot-control: medium hand, "
                                    f"pot={pot_to_stack:.0%}, call only"
                                ),
                            )
                    else:
                        # Large call with medium hand when pot already big → fold
                        if ActionType.FOLD in valid:
                            return BotAction(
                                action=Action(type=ActionType.FOLD),
                                reasoning=(
                                    f"pot-control: medium hand, "
                                    f"pot={pot_to_stack:.0%}, "
                                    f"call={call_fraction:.0%}, fold"
                                ),
                            )
                else:
                    # Not facing bet: check to control pot
                    if ActionType.CHECK in valid and state.street != Street.FLOP:
                        return BotAction(
                            action=Action(type=ActionType.CHECK),
                            reasoning=(
                                f"pot-control: medium hand, "
                                f"pot={pot_to_stack:.0%}, "
                                f"check {state.street.value}"
                            ),
                        )

            # Even with small pot: if we already raised this hand, stop
            if my_hand_raises >= 1 and state.street != Street.FLOP:
                if ActionType.CHECK in valid:
                    return BotAction(
                        action=Action(type=ActionType.CHECK),
                        reasoning=(
                            f"pot-control: medium hand, "
                            f"already raised {my_hand_raises}x, check"
                        ),
                    )

        # === WEAK/AIR hands (bucket <= 1) ===
        if hand_bucket <= 1:
            # Any significant pot → play very passively or fold
            pot_thresh = 0.08 if stack_bb >= 150 else 0.12

            if to_call > 0:
                call_fraction = to_call / max(total_stack, 1)
                # Very deep: fold anything significant
                if stack_bb >= 150 and call_fraction > 0.05:
                    if ActionType.FOLD in valid:
                        logger.info(
                            "pot-control: weak(%d) %.0fbb fold (call=%.0f%%)",
                            hand_bucket, stack_bb, call_fraction * 100,
                        )
                        return BotAction(
                            action=Action(type=ActionType.FOLD),
                            reasoning=(
                                f"pot-control: weak hand at {stack_bb:.0f}bb, "
                                f"call={call_fraction:.0%}, fold"
                            ),
                        )
                # Deep: fold if call is significant
                if call_fraction > 0.10:
                    if ActionType.FOLD in valid:
                        return BotAction(
                            action=Action(type=ActionType.FOLD),
                            reasoning=(
                                f"pot-control: weak hand, "
                                f"call={call_fraction:.0%}, fold"
                            ),
                        )
            else:
                # Not facing bet: check on turn/river
                if state.street in (Street.TURN, Street.RIVER):
                    if ActionType.CHECK in valid:
                        return BotAction(
                            action=Action(type=ActionType.CHECK),
                            reasoning=(
                                f"pot-control: weak hand at {stack_bb:.0f}bb, "
                                f"check {state.street.value}"
                            ),
                        )

        return None  # no pot control needed

    # =================================================================
    # Profile updating
    # =================================================================

    def _update_profiles(self, state: GameState) -> None:
        """Update opponent profiles from the current hand's action history.

        Called once per decision. Uses a flag to avoid double-counting
        actions within the same hand.
        """
        history = self._get_action_history()
        if not history:
            return

        # Use hand_number as dedup key — only process new hands
        hand_id = getattr(self, "_last_profiled_hand", -1)
        current_hand = state.hand_number if hasattr(state, "hand_number") else 0
        if current_hand <= hand_id:
            return
        self._last_profiled_hand = current_hand

        # Register new hand for all active seats
        active_seats = [
            ps.seat for ps in state.seats if not ps.is_eliminated
        ]
        self._profile_tracker.new_hand(active_seats)

        # Track preflop actions
        preflop = [a for a in history if a.get("street") == "preflop"]
        raise_count = 0
        first_raiser_seat = None
        for a in preflop:
            seat_num = a["seat_number"]
            if seat_num == self.seat:
                continue  # don't profile self
            if seat_num < 1 or seat_num > len(state.seats):
                continue
            pos = state.seats[seat_num - 1].position
            action_type = a["action_type"]

            is_first_raiser = (
                action_type in ("raise", "allin") and raise_count == 0
            )
            if action_type in ("raise", "allin"):
                raise_count += 1
                if first_raiser_seat is None:
                    first_raiser_seat = seat_num

            self._profile_tracker.record_preflop(
                seat_num, action_type, pos,
                is_first_raiser=is_first_raiser,
                facing_3bet=(raise_count >= 2 and action_type == "fold"),
                facing_open=(raise_count >= 1 and pos == "BB"),
                has_3bet_opp=(raise_count == 1),
            )

        # Track postflop actions
        for street_name in ("flop", "turn", "river"):
            street_actions = [
                a for a in history if a.get("street") == street_name
            ]
            pfa_seat = first_raiser_seat
            for a in street_actions:
                seat_num = a["seat_number"]
                if seat_num == self.seat:
                    continue
                self._profile_tracker.record_postflop(
                    seat_num, a["action_type"], street_name,
                    is_pfa=(seat_num == pfa_seat),
                )

    # =================================================================
    # Opponent identification
    # =================================================================

    def _find_primary_opponent(self, state: GameState):
        """Find the primary opponent, preferring the current bettor.

        When facing a bet/raise, the bettor is the most relevant opponent
        for range construction and solver modeling.  In multiway pots,
        picking the wrong opponent (e.g. a player who checked) causes the
        solver to build an incorrect game tree and may produce nonsensical
        actions (e.g. folding a set).
        """
        candidates = [
            ps for ps in state.seats
            if ps.seat != self.seat
            and not ps.is_eliminated
            and (ps.is_active or ps.is_allin)
        ]
        if not candidates:
            return None

        # If there is a bet to call, prefer the opponent who made it
        to_call = state.current_bet - (
            state.seats[self.seat - 1].current_bet
            if 1 <= self.seat <= len(state.seats)
            else 0
        )
        if to_call > 0:
            # The bettor is the opponent whose current_bet == state.current_bet
            bettors = [
                ps for ps in candidates
                if ps.current_bet == state.current_bet
            ]
            if bettors:
                # Among bettors, pick the largest stack
                return max(bettors, key=lambda ps: ps.stack + ps.current_bet)

            # Fallback: pick the opponent with the highest current_bet
            max_bet_opp = max(candidates, key=lambda ps: ps.current_bet)
            if max_bet_opp.current_bet > 0:
                return max_bet_opp

        # No bet to face: pick the largest stack (original behavior)
        return max(candidates, key=lambda ps: ps.stack + ps.current_bet)

    # =================================================================
    # Position check
    # =================================================================

    @staticmethod
    def _is_in_position(state: GameState, bot_seat: int, opp_seat: int) -> bool:
        """Check if bot acts after opponent on post-flop streets."""
        dealer = state.dealer_seat
        seats = [ps.seat for ps in state.seats if not ps.is_eliminated]
        if not seats:
            return True

        def dist_from_dealer(s: int) -> int:
            return (s - dealer) % 9

        return dist_from_dealer(bot_seat) > dist_from_dealer(opp_seat)

    # =================================================================
    # Preflop action reconstruction
    # =================================================================

    def _reconstruct_preflop_actions(
        self, state: GameState, opp_seat: int,
    ) -> list[tuple[str, str]]:
        """Reconstruct ALL preflop raise/call actions for category inference.

        Returns actions from ALL players (not just opponent) so that
        infer_category can correctly distinguish openraising vs 3betting
        vs flatting, etc.
        """
        opp = state.seats[opp_seat - 1]
        history = self._get_action_history()
        preflop = [a for a in history if a.get("street") == "preflop"]

        if preflop:
            actions: list[tuple[str, str]] = []
            for a in preflop:
                seat_num = a["seat_number"]
                if seat_num < 1 or seat_num > len(state.seats):
                    continue
                pos = state.seats[seat_num - 1].position
                action_type = a["action_type"]
                if action_type in ("raise", "allin"):
                    actions.append((pos, "raise"))
                elif action_type == "call":
                    actions.append((pos, "call"))
            if actions:
                return actions
            # No meaningful actions found — likely limped
            return [(opp.position, "call")]

        # Fallback: estimate from pot size
        total_in_pot = sum(p.amount for p in state.pots) + sum(
            ps.current_bet for ps in state.seats
        )
        blind_total = state.small_blind + state.big_blind

        if total_in_pot <= blind_total * 1.5:
            return [(opp.position, "call")]

        actions_fb: list[tuple[str, str]] = [(opp.position, "raise")]
        if total_in_pot > blind_total * 5:
            actions_fb.append((opp.position, "raise"))
        return actions_fb

    # =================================================================
    # Action conversion
    # =================================================================

    @staticmethod
    def _sample_action(strategy: list[float]) -> int:
        """Sample an action index from a probability distribution."""
        total = sum(strategy)
        if total <= 0:
            return 0
        r = random.random() * total
        cumulative = 0.0
        for i, prob in enumerate(strategy):
            cumulative += prob
            if r <= cumulative:
                return i
        return len(strategy) - 1

    def _convert_action(
        self,
        sg_action,
        state: GameState,
        player,
        valid: list[ActionType],
    ) -> Action:
        """Convert a subgame action to an engine Action.

        Applies sizing jitter to CFR raise amounts for consistency with
        the polarized fallback strategy: each sizing line gets slight
        randomization so opponents can't read exact bet patterns.
        """
        label = sg_action.label
        target_type = _LABEL_TO_ACTION.get(label, ActionType.FOLD)

        # Ensure valid
        if target_type not in valid:
            if label in (SubgameActionLabel.RAISE_HALF,
                         SubgameActionLabel.RAISE_POT,
                         SubgameActionLabel.RAISE_2X):
                if ActionType.RAISE in valid:
                    target_type = ActionType.RAISE
                elif ActionType.CALL in valid:
                    return Action(type=ActionType.CALL)
                elif ActionType.CHECK in valid:
                    return Action(type=ActionType.CHECK)
                else:
                    return Action(type=ActionType.FOLD)

            elif label == SubgameActionLabel.ALLIN:
                if ActionType.ALLIN in valid:
                    target_type = ActionType.ALLIN
                elif ActionType.RAISE in valid:
                    target_type = ActionType.RAISE
                else:
                    return Action(type=ActionType.CALL if ActionType.CALL in valid
                                  else ActionType.FOLD)

            elif label == SubgameActionLabel.CHECK:
                if ActionType.CHECK not in valid:
                    # CHECK not available (facing a bet) → CALL is the
                    # closest equivalent, NOT FOLD.  Folding a strong
                    # hand because the solver modeled a check node is a
                    # critical error (see 3-way pot bug).
                    if ActionType.CALL in valid:
                        return Action(type=ActionType.CALL)
                    return Action(type=ActionType.FOLD if ActionType.FOLD in valid
                                  else valid[0])

            elif label == SubgameActionLabel.CALL:
                if ActionType.CALL not in valid:
                    if ActionType.CHECK in valid:
                        return Action(type=ActionType.CHECK)
                    return Action(type=ActionType.FOLD)

            elif ActionType.CHECK in valid:
                return Action(type=ActionType.CHECK)
            elif ActionType.FOLD in valid:
                return Action(type=ActionType.FOLD)
            else:
                return Action(type=valid[0])

        # Compute amount for raise/allin
        if target_type == ActionType.RAISE:
            amount = sg_action.amount

            # Apply sizing-line aware jitter to avoid exploitable patterns
            # Each line gets ±10% randomness, matching fallback sizing ranges
            jitter = 0.93 + random.random() * 0.14  # 0.93 ~ 1.07
            amount = int(amount * jitter)

            # Deep-stack raise cap: prevent overcommitting when very deep
            conv_stack_bb = player.stack / max(state.big_blind, 1)
            if conv_stack_bb >= 100:
                hb_conv = classify_hand(
                    tuple(player.hole_cards[:2]),
                    list(state.community_cards),
                )
                # Medium or weaker: cap raise to 25% of stack
                if hb_conv <= 2:
                    max_bet_cap = int((player.stack + player.current_bet) * 0.25)
                    if amount > max_bet_cap:
                        amount = max_bet_cap

            min_raise_to = state.current_bet + state.min_raise
            max_raise_to = player.current_bet + player.stack
            amount = max(amount, min_raise_to)
            amount = min(amount, max_raise_to)
            if amount >= max_raise_to:
                if ActionType.ALLIN in valid:
                    # ICM check: don't implicitly convert to all-in
                    icm_ctx = self._build_icm_ctx(state)
                    hb = classify_hand(
                        tuple(player.hole_cards[:2]),
                        list(state.community_cards),
                    )
                    if icm_should_avoid_allin(icm_ctx, hb):
                        # Cap at 75% stack instead of going all-in
                        amount = min(amount, int(max_raise_to * 0.75))
                        amount = max(amount, min_raise_to)
                    else:
                        return Action(type=ActionType.ALLIN, amount=max_raise_to)
            return Action(type=ActionType.RAISE, amount=amount)

        if target_type == ActionType.ALLIN:
            amount = player.current_bet + player.stack
            return Action(type=ActionType.ALLIN, amount=amount)

        return Action(type=target_type, amount=0)

    # =================================================================
    # Pre-solve cache lookup
    # =================================================================

    def _try_presolve_lookup(
        self,
        state: GameState,
        valid: list[ActionType],
        hole: tuple,
        player,
        bot_is_ip: bool,
        opp_bet: int,
        bot_bet: int,
        spr: float,
    ) -> BotAction | None:
        """Try to use a pre-solved strategy from the cache.

        Returns a BotAction if cache hit with sufficient confidence,
        or None to fall through to the live solver.

        IMPORTANT: Only used for the first action on a street. If the bot
        already has chips committed this street (bot_bet > 0), it means
        we're in a re-raise situation — presolve scenarios don't cover
        raise-war dynamics, so we fall through to the live solver.
        """
        if not self._presolve_cache.is_loaded:
            return None

        # Skip presolve in re-raise situations: if bot already bet this
        # street, subsequent decisions are raise-war dynamics that presolve
        # can't model (it only has "check" vs "bet" facing).
        if bot_bet > 0:
            return None

        texture = classify_board(list(state.community_cards))
        if texture == "unknown":
            return None

        hand_bucket = classify_hand((hole[0], hole[1]), list(state.community_cards))
        spr_bucket = 0 if spr < 2 else (1 if spr < 6 else 2)
        facing = "bet" if opp_bet > bot_bet else "check"
        position = "IP" if bot_is_ip else "OOP"

        key = PresolveKey(
            street=state.street.value,
            texture=texture,
            position=position,
            facing=facing,
            spr_bucket=spr_bucket,
            hand_bucket=hand_bucket,
        )

        cached = self._presolve_cache.lookup(key)
        if cached is None or cached.confidence < 0.7:
            return None

        # Map 7-float strategy vector to valid engine actions
        # strategy indices: [FOLD, CHECK, CALL, RAISE_HALF, RAISE_POT, RAISE_2X, ALLIN]
        strategy = cached.strategy

        # Build mapping from strategy index to valid action
        action_map: list[tuple[int, ActionType]] = []
        label_to_action = {
            0: ActionType.FOLD,
            1: ActionType.CHECK,
            2: ActionType.CALL,
            3: ActionType.RAISE,   # RAISE_HALF
            4: ActionType.RAISE,   # RAISE_POT
            5: ActionType.RAISE,   # RAISE_2X
            6: ActionType.ALLIN,
        }

        # Filter to valid actions and renormalize
        valid_probs: list[tuple[ActionType, float, int]] = []
        for idx, prob in enumerate(strategy):
            if prob <= 0.001:
                continue
            action_type = label_to_action[idx]
            if action_type in valid:
                valid_probs.append((action_type, prob, idx))

        if not valid_probs:
            return None

        # Normalize
        total = sum(p for _, p, _ in valid_probs)
        if total <= 0:
            return None

        # Sample action
        r = random.random() * total
        cumulative = 0.0
        chosen_type = valid_probs[0][0]
        chosen_idx = valid_probs[0][2]
        for action_type, prob, idx in valid_probs:
            cumulative += prob
            if r <= cumulative:
                chosen_type = action_type
                chosen_idx = idx
                break

        # Convert to concrete action with appropriate sizing
        if chosen_type == ActionType.RAISE:
            pot_total = sum(p.amount for p in state.pots)
            street_bets = sum(ps.current_bet for ps in state.seats)
            effective_pot = pot_total + street_bets

            # Map strategy index to raise fraction
            if chosen_idx == 3:     # RAISE_HALF
                frac = 0.5
            elif chosen_idx == 4:   # RAISE_POT
                frac = 1.0
            else:                   # RAISE_2X
                frac = 2.0

            amount = state.current_bet + int(effective_pot * frac)
            min_raise_to = state.current_bet + state.min_raise
            max_raise_to = player.current_bet + player.stack
            amount = max(amount, min_raise_to)
            amount = min(amount, max_raise_to)

            if amount >= max_raise_to and ActionType.ALLIN in valid:
                concrete = Action(type=ActionType.ALLIN, amount=max_raise_to)
            else:
                concrete = Action(type=ActionType.RAISE, amount=amount)
        elif chosen_type == ActionType.ALLIN:
            amount = player.current_bet + player.stack
            concrete = Action(type=ActionType.ALLIN, amount=amount)
        else:
            concrete = Action(type=chosen_type, amount=0)

        strat_str = "/".join(f"{p:.0%}" for p in strategy)
        logger.info(
            "cfr2-presolve: %s tex=%s pos=%s face=%s spr=%d hand=%d "
            "conf=%.2f strat=[%s] -> %s",
            state.street.value, texture, position, facing,
            spr_bucket, hand_bucket, cached.confidence,
            strat_str, concrete.type.value,
        )

        return BotAction(
            action=concrete,
            reasoning=(
                f"presolve: tex={texture} pos={position} "
                f"face={facing} spr={spr_bucket} hand={hand_bucket} "
                f"conf={cached.confidence:.2f}"
            ),
        )

    # =================================================================
    # C-bet engine (Phase 1)
    # =================================================================

    @staticmethod
    def _cbet_sizing(
        texture: str, spr: float, is_3bet_pot: bool,
    ) -> tuple[float, float]:
        """Board texture → (freq_modifier, bet_size_fraction).

        Masterclass bet sizing matrix:
        - Dry board + nut advantage → 25-33% pot (high freq)
        - Wet board + protection → 66-75% pot (low freq)
        - Paired board → 33% pot (high freq)
        - 3bet pot → 33% pot or all-in
        """
        if is_3bet_pot:
            return (1.20, 0.33) if spr < 2 else (0.90, 0.33)

        parts = texture.split("_")
        if len(parts) < 4:
            return (1.0, 0.50)

        height, flush, pairing, connectivity = (
            parts[0], parts[1], parts[2], parts[3],
        )

        freq_mod = 1.0
        size = 0.50

        # Dry board: small size, high frequency (nut advantage retained)
        if flush == "rainbow" and connectivity == "dry":
            freq_mod = 1.20
            size = 0.25 if pairing == "unpaired" else 0.33
        # Monotone: big size, low frequency (opponent has flush draws)
        elif flush == "mono":
            freq_mod = 0.65
            size = 0.75
        # Wet (twotone + connected): big size, lower frequency
        elif flush == "twotone" and connectivity == "conn":
            freq_mod = 0.75
            size = 0.66
        # Paired board: small size, high frequency
        elif pairing == "paired":
            freq_mod = 1.10
            size = 0.33
        # Connected rainbow: medium
        elif connectivity == "conn":
            freq_mod = 0.85
            size = 0.60
        # Twotone but not connected: medium
        elif flush == "twotone":
            freq_mod = 0.90
            size = 0.55

        # High board favors PFA (more overcards in PFA range)
        if height == "high":
            freq_mod *= 1.10
        elif height == "low":
            freq_mod *= 0.90

        return (freq_mod, size)

    def _cbet_decision(
        self,
        state: GameState,
        valid: list[ActionType],
        hole: tuple,
        player,
        opp,
        bot_is_ip: bool,
        opp_bet: int,
        bot_bet: int,
        spr: float,
    ) -> BotAction | None:
        """C-bet engine: theory-based decision for PFA on flop.

        Fires when: PFA + flop + not facing bet + heads-up.
        Uses position matchup, board texture, SPR, and hand strength
        to determine C-bet frequency and sizing.

        Phase 4 extension: also handles turn/river barreling for PFA.
        """
        # Only when not facing a bet (checked to us)
        if opp_bet > bot_bet:
            return None

        if not self._is_pfa(state):
            return None

        # Count active opponents for multiway adjustments
        active_count = sum(
            1 for ps in state.seats
            if not ps.is_eliminated and (ps.is_active or ps.is_allin)
        )
        is_multiway = active_count > 2

        # Compute C-bet frequency — street-dependent base
        pos_key = (player.position.upper(), opp.position.upper())

        if state.street == Street.FLOP:
            base_freq = _CBET_BASE_FREQ.get(pos_key, 0.50)
        elif state.street == Street.TURN:
            # Turn barrel: tighter than flop C-bet
            base_freq = _CBET_BASE_FREQ.get(pos_key, 0.50) * 0.65
        elif state.street == Street.RIVER:
            # River barrel: even tighter (thin value + polarized bluffs)
            base_freq = _CBET_BASE_FREQ.get(pos_key, 0.50) * 0.45
        else:
            return None

        texture = classify_board(list(state.community_cards))
        if texture == "unknown":
            return None

        is_3bet = self._is_3bet_pot(state)
        freq_mod, bet_frac = self._cbet_sizing(texture, spr, is_3bet)

        # Deep-stack sizing reduction: smaller bets when very deep
        # This prevents pot from spiraling when SPR is high
        stack_bb = player.stack / max(state.big_blind, 1)
        if stack_bb >= 200:
            bet_frac *= 0.60   # use 60% of normal sizing when 200bb+
            freq_mod *= 0.80   # also reduce frequency
        elif stack_bb >= 100:
            bet_frac *= 0.75   # 75% of normal sizing when 100-200bb
            freq_mod *= 0.90

        # Hand strength adjustment
        hand_bucket = classify_hand(
            (hole[0], hole[1]), list(state.community_cards),
        )

        if hand_bucket >= 4:      # MONSTER: almost always bet
            hand_mod = 1.40
        elif hand_bucket >= 3:    # STRONG: often bet
            hand_mod = 1.25
        elif hand_bucket >= 2:    # MEDIUM: standard
            hand_mod = 1.0
        elif hand_bucket >= 1:    # WEAK: rarely
            hand_mod = 0.60
        else:                     # AIR: bluff frequency
            hand_mod = 0.50

        # Turn/river barreling: draw-aware adjustments
        if state.street in (Street.TURN, Street.RIVER):
            hc = classify_hand_draws(
                (hole[0], hole[1]), list(state.community_cards),
            )
            if state.street == Street.TURN:
                # Turn barrel: boost if we have draws (semi-bluff)
                if hc.has_strong_draw:
                    hand_mod *= 1.40  # semi-bluff with flush draw / OESD
                elif hc.has_gutshot:
                    hand_mod *= 1.15  # occasional semi-bluff
                # Reduce for pure air on turn (harder to bluff)
                elif hand_bucket == 0 and not hc.has_any_draw:
                    hand_mod *= 0.50  # pure air, no draw → rarely barrel
            else:  # RIVER
                # River: draw missed → convert to bluff (blocker-dependent)
                blocker = has_nut_blocker(
                    (hole[0], hole[1]), state.community_cards,
                )
                if hand_bucket <= 1 and blocker:
                    hand_mod = 0.70  # blocker bluff on river
                elif hand_bucket <= 1 and not blocker:
                    hand_mod *= 0.30  # no blocker, rarely bluff river
                # Strong hand on river: thin value bet
                elif hand_bucket >= 3:
                    hand_mod *= 1.10  # value bet

        # SPR adjustment: low SPR → higher frequency
        if spr < 2:
            spr_mod = 1.20
        elif spr < 4:
            spr_mod = 1.05
        else:
            spr_mod = 1.0

        # Position: IP can C-bet more freely
        pos_mod = 1.10 if bot_is_ip else 0.90

        # Exploitative adjustment
        opp_profile = self._profile_tracker.get_profile(opp.seat)
        exploit = ExploitAdjustments.get_adjustments(opp_profile)
        exploit_mod = 1.0
        if hand_bucket <= 1:
            exploit_mod = exploit.get("bluff_mult", 1.0)
        elif hand_bucket >= 3:
            if exploit.get("cbet_defend_mult", 1.0) < 1.0:
                exploit_mod = 1.15

        # ICM adjustment: reduce bluffs near bubble + entry stage modifier
        icm_ctx = self._build_icm_ctx(state)
        icm_bluff_mod = icm_bluff_adjustment(icm_ctx)
        entry_bluff_mod = entry_stage_bluff_modifier(icm_ctx)
        icm_tight_mod = icm_tightness_modifier(icm_ctx)
        if hand_bucket <= 1:
            exploit_mod *= icm_bluff_mod * entry_bluff_mod
        # Post-reg tightness: reduce overall c-bet frequency
        if icm_tight_mod < 1.0:
            exploit_mod *= icm_tight_mod

        # Multiway adjustment: tighter ranges, larger sizing, no bluffs
        mw_mod = 1.0
        if is_multiway:
            # 3+ players: reduce C-bet frequency substantially
            mw_mod = 0.45 if active_count == 3 else 0.30
            # Only value bet in multiway — no bluffs
            if hand_bucket <= 1:
                mw_mod *= 0.20  # almost never bluff multiway
            # Increase sizing for multiway protection
            bet_frac = max(bet_frac, 0.66)  # at least 66% pot multiway

        # Fix 3: Multi-street bluff penalty
        # If we bluffed previous street(s), dramatically reduce bluff freq
        bluff_penalty = 1.0
        if hand_bucket <= 1:
            prev_bluffs = len(self._bluff_streets)
            if prev_bluffs >= 2:
                bluff_penalty = 0.05  # bluffed 2 streets → almost never bluff again
            elif prev_bluffs == 1:
                bluff_penalty = 0.30  # bluffed 1 street → rarely bluff again

        cbet_freq = min(
            base_freq * freq_mod * hand_mod * spr_mod * pos_mod * exploit_mod * mw_mod * bluff_penalty,
            0.95,
        )

        if random.random() < cbet_freq and ActionType.RAISE in valid:
            # Track bluffs for multi-street consistency (Fix 3)
            if hand_bucket <= 1:
                self._bluff_streets.add(state.street.value)

            pot_total = sum(p.amount for p in state.pots)
            street_bets = sum(ps.current_bet for ps in state.seats)
            effective_pot = pot_total + street_bets

            jitter = 0.90 + random.random() * 0.20  # ±10%
            amount = state.current_bet + int(effective_pot * bet_frac * jitter)

            min_raise_to = state.current_bet + state.min_raise
            max_raise_to = player.current_bet + player.stack
            amount = max(amount, min_raise_to)
            amount = min(amount, max_raise_to)

            # Fix 2: Don't commit >50% stack with bottom/low pair
            if hand_bucket <= 1 and amount > max_raise_to * 0.50:
                # Cap bet size — don't overcommit with weak hands
                amount = min(amount, int(max_raise_to * 0.50))
                amount = max(amount, min_raise_to)

            # If bet commits >80% of stack, just all-in (only for strong hands)
            if amount >= max_raise_to * 0.80 and ActionType.ALLIN in valid:
                if hand_bucket >= 3:
                    # ICM check before committing all-in
                    if not icm_should_avoid_allin(icm_ctx, hand_bucket):
                        logger.info(
                            "cbet-engine: tex=%s allin(committed) hand=%d spr=%.1f",
                            texture, hand_bucket, spr,
                        )
                        return BotAction(
                            action=Action(type=ActionType.ALLIN, amount=max_raise_to),
                            reasoning=(
                                f"cbet-engine: tex={texture} allin "
                                f"hand={hand_bucket} spr={spr:.1f}"
                            ),
                        )
                    # ICM blocks all-in: cap the bet size
                    amount = min(amount, int(max_raise_to * 0.75))
                    amount = max(amount, min_raise_to)
                # Weak hand committed >80% → just check/fold instead
                if ActionType.CHECK in valid:
                    return BotAction(
                        action=Action(type=ActionType.CHECK),
                        reasoning=f"cbet-engine: weak hand overcommit, check",
                    )
                return None

            logger.info(
                "cbet-engine: tex=%s %s/%s freq=%.0f%% size=%.0f%% "
                "hand=%d spr=%.1f 3bet=%s amt=%d",
                texture, player.position, opp.position,
                cbet_freq * 100, bet_frac * 100,
                hand_bucket, spr, is_3bet, amount,
            )
            return BotAction(
                action=Action(type=ActionType.RAISE, amount=amount),
                reasoning=(
                    f"cbet-engine: tex={texture} freq={cbet_freq:.0%} "
                    f"size={bet_frac:.0%} hand={hand_bucket}"
                ),
            )

        # Check
        if ActionType.CHECK in valid:
            logger.info(
                "cbet-engine: tex=%s check freq=%.0f%% hand=%d",
                texture, cbet_freq * 100, hand_bucket,
            )
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=(
                    f"cbet-engine: check tex={texture} "
                    f"freq={cbet_freq:.0%} hand={hand_bucket}"
                ),
            )

        return None

    # =================================================================
    # Check-raise engine (Phase 2)
    # =================================================================

    def _check_raise_decision(
        self,
        state: GameState,
        valid: list[ActionType],
        hole: tuple,
        player,
        opp,
        bot_is_ip: bool,
        opp_bet: int,
        bot_bet: int,
        spr: float,
    ) -> BotAction | None:
        """Check-raise engine: theory-based decision for OOP defender.

        Fires when: OOP + facing bet + not PFA + heads-up + flop/turn.
        Uses made hand classification + draw detection to determine
        check-raise frequency for value, protection, and bluffs.
        """
        # Only OOP (check-raise is an OOP weapon)
        if bot_is_ip:
            return None

        # Must be facing a bet
        if opp_bet <= bot_bet:
            return None

        # Only when we're NOT the PFA (defender/cold-caller)
        if self._is_pfa(state):
            return None

        # Only flop/turn (river check-raise is rare)
        if state.street not in (Street.FLOP, Street.TURN):
            return None

        # Only heads-up
        active_count = sum(
            1 for ps in state.seats
            if not ps.is_eliminated and (ps.is_active or ps.is_allin)
        )
        if active_count > 2:
            return None

        if ActionType.RAISE not in valid:
            return None

        # Classify hand + draws
        hc = classify_hand_draws(
            (hole[0], hole[1]), list(state.community_cards),
        )
        texture = classify_board(list(state.community_cards))
        blocker = has_nut_blocker((hole[0], hole[1]), state.community_cards)
        is_wet = "conn" in texture or "twotone" in texture or "mono" in texture

        # Determine check-raise frequency based on hand classification
        cr_freq = 0.0
        cr_reason = ""

        # --- VALUE check-raises ---
        if hc.made_hand == "set":
            # Sets: high frequency on wet boards, lower on dry (slowplay)
            cr_freq = 0.75 if is_wet else 0.35
            cr_reason = "value-set"

        elif hc.made_hand == "two_pair":
            cr_freq = 0.65 if is_wet else 0.30
            cr_reason = "value-twopair"

        # --- PROTECTION check-raises ---
        elif hc.made_hand == "overpair" and is_wet:
            cr_freq = 0.45
            cr_reason = "protect-overpair"

        elif hc.made_hand == "top_pair" and hc.has_strong_draw:
            # Top pair + flush draw / OESD = strong combo
            cr_freq = 0.55
            cr_reason = "protect-tp+draw"

        elif hc.made_hand == "top_pair" and is_wet:
            cr_freq = 0.25
            cr_reason = "protect-tp-wet"

        # --- BLUFF check-raises ---
        elif hc.has_flush_draw and hc.has_gutshot:
            # Combo draw: FD + gutshot (12+ outs)
            cr_freq = 0.55
            cr_reason = "bluff-combo-draw"

        elif hc.has_oesd and hc.has_backdoor_fd:
            # OESD + backdoor FD
            cr_freq = 0.40
            cr_reason = "bluff-oesd+bfd"

        elif hc.has_gutshot and hc.has_backdoor_fd:
            # Gutshot + backdoor FD (good bluff candidate per masterclass)
            cr_freq = 0.35
            cr_reason = "bluff-gut+bfd"

        elif hc.has_oesd:
            # Pure OESD: prefer calling, occasional check-raise
            cr_freq = 0.20
            cr_reason = "bluff-oesd"

        elif blocker and hc.made_hand == "high_card" and hc.has_any_draw:
            # Nut blocker + draw = decent bluff candidate
            cr_freq = 0.30
            cr_reason = "bluff-blocker+draw"

        else:
            return None  # Not a check-raise candidate

        # Turn adjustment: tighter check-raises (less draw equity)
        if state.street == Street.TURN:
            cr_freq *= 0.70

        # SPR adjustment: low SPR → more check-raise-jams
        if spr < 2:
            cr_freq *= 1.30

        # ICM + entry-stage bluff modifier for bluff check-raises
        if cr_reason.startswith("bluff"):
            icm_ctx = self._build_icm_ctx(state)
            cr_freq *= entry_stage_bluff_modifier(icm_ctx)
            cr_freq *= icm_tightness_modifier(icm_ctx)

        cr_freq = min(cr_freq, 0.80)

        if random.random() >= cr_freq:
            return None  # Check-raise declined, fall through

        # Check-raise sizing: ~3x the bet
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)

        # ICM context for all-in checks
        icm_ctx_cr = self._build_icm_ctx(state)
        hand_bucket_cr = classify_hand(
            (hole[0], hole[1]), list(state.community_cards),
        )

        raise_to = int(opp_bet * 3.0)
        # On low SPR, jam instead
        max_raise_to = player.current_bet + player.stack
        if spr < 2.5 and ActionType.ALLIN in valid:
            if not icm_should_avoid_allin(icm_ctx_cr, hand_bucket_cr):
                logger.info(
                    "cr-engine: %s tex=%s spr=%.1f -> jam",
                    cr_reason, texture, spr,
                )
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=max_raise_to),
                    reasoning=f"cr-engine: {cr_reason} jam spr={spr:.1f}",
                )

        min_raise_to = state.current_bet + state.min_raise
        raise_to = max(raise_to, min_raise_to)
        raise_to = min(raise_to, max_raise_to)

        if raise_to >= max_raise_to * 0.75 and ActionType.ALLIN in valid:
            if not icm_should_avoid_allin(icm_ctx_cr, hand_bucket_cr):
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=max_raise_to),
                    reasoning=f"cr-engine: {cr_reason} jam(committed)",
                )
            # ICM: cap instead of jamming
            raise_to = min(raise_to, int(max_raise_to * 0.70))
            raise_to = max(raise_to, min_raise_to)

        logger.info(
            "cr-engine: %s tex=%s made=%s draws=%d freq=%.0f%% amt=%d",
            cr_reason, texture, hc.made_hand,
            hc.draw_count, cr_freq * 100, raise_to,
        )
        return BotAction(
            action=Action(type=ActionType.RAISE, amount=raise_to),
            reasoning=(
                f"cr-engine: {cr_reason} tex={texture} "
                f"made={hc.made_hand} freq={cr_freq:.0%}"
            ),
        )

    # =================================================================
    # Donk bet engine (Phase 7)
    # =================================================================

    def _donk_bet_decision(
        self,
        state: GameState,
        valid: list[ActionType],
        hole: tuple,
        player,
        opp,
        bot_is_ip: bool,
        opp_bet: int,
        bot_bet: int,
        spr: float,
    ) -> BotAction | None:
        """Donk bet engine: OOP cold-caller bets into PFA.

        Fires when: OOP + not PFA + not facing bet + heads-up + flop/turn.
        Board must significantly favor caller's range (low/connected boards).

        Per Bencb masterclass: donk betting is situationally correct when
        the board heavily favors the caller's range over the PFA's range.
        """
        # Only OOP and not facing a bet
        if bot_is_ip:
            return None
        if opp_bet > bot_bet:
            return None
        if self._is_pfa(state):
            return None
        # Only flop/turn
        if state.street not in (Street.FLOP, Street.TURN):
            return None
        # Only heads-up
        active_count = sum(
            1 for ps in state.seats
            if not ps.is_eliminated and (ps.is_active or ps.is_allin)
        )
        if active_count > 2:
            return None
        if ActionType.RAISE not in valid:
            return None

        texture = classify_board(list(state.community_cards))
        if texture == "unknown":
            return None

        hc = classify_hand_draws(
            (hole[0], hole[1]), list(state.community_cards),
        )
        hand_bucket = classify_hand(
            (hole[0], hole[1]), list(state.community_cards),
        )

        # Donk bet conditions: board must favor caller's range
        # Low/connected boards favor flat-calling ranges (small pairs, suited connectors)
        parts = texture.split("_")
        if len(parts) < 4:
            return None
        height, flush_draw, pairing, connectivity = parts[0], parts[1], parts[2], parts[3]

        is_low_connected = height == "low" and connectivity in ("conn", "gap")
        is_monotone = flush_draw == "mono"
        is_paired_low = pairing == "paired" and height in ("low", "mid")

        # Only donk on boards that favor caller's range
        if not (is_low_connected or is_monotone or is_paired_low):
            return None

        donk_freq = 0.0
        donk_reason = ""

        # Value donks: strong made hands on favorable boards
        if hc.made_hand == "set":
            donk_freq = 0.60 if is_low_connected else 0.40
            donk_reason = "donk-value-set"
        elif hc.made_hand == "two_pair":
            donk_freq = 0.50 if is_low_connected else 0.30
            donk_reason = "donk-value-twopair"
        elif hc.made_hand == "overpair" and is_low_connected:
            # Overpair on low board: strong protection donk
            donk_freq = 0.40
            donk_reason = "donk-protect-overpair"
        elif hc.made_hand == "top_pair" and is_low_connected:
            donk_freq = 0.30
            donk_reason = "donk-protect-tp"
        # Bluff donks: strong draws on favorable textures
        elif hc.has_flush_draw and is_monotone:
            donk_freq = 0.45
            donk_reason = "donk-bluff-fd-mono"
        elif hc.has_strong_draw and is_low_connected:
            donk_freq = 0.35
            donk_reason = "donk-bluff-draw"
        elif hc.has_gutshot and hc.has_backdoor_fd:
            donk_freq = 0.20
            donk_reason = "donk-bluff-gut+bfd"
        else:
            return None

        # Turn donk: tighter
        if state.street == Street.TURN:
            donk_freq *= 0.65

        # ICM + entry-stage modifier for bluff donks
        if donk_reason.startswith("donk-bluff"):
            icm_ctx = self._build_icm_ctx(state)
            donk_freq *= entry_stage_bluff_modifier(icm_ctx)
            donk_freq *= icm_tightness_modifier(icm_ctx)

        donk_freq = min(donk_freq, 0.65)

        if random.random() >= donk_freq:
            return None

        # Donk sizing: 50-75% pot (protect + extract value)
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        effective_pot = pot_total + street_bets

        size_frac = 0.66 if hand_bucket >= 3 else 0.50
        jitter = 0.90 + random.random() * 0.20
        amount = state.current_bet + int(effective_pot * size_frac * jitter)

        min_raise_to = state.current_bet + state.min_raise
        max_raise_to = player.current_bet + player.stack
        amount = max(amount, min_raise_to)
        amount = min(amount, max_raise_to)

        # Low SPR donk-jam (with ICM check)
        if spr < 2.0 and ActionType.ALLIN in valid and hand_bucket >= 2:
            icm_ctx_donk = self._build_icm_ctx(state)
            if not icm_should_avoid_allin(icm_ctx_donk, hand_bucket):
                logger.info(
                    "donk-engine: %s jam spr=%.1f hand=%d",
                    donk_reason, spr, hand_bucket,
                )
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=max_raise_to),
                    reasoning=f"donk-engine: {donk_reason} jam spr={spr:.1f}",
                )

        logger.info(
            "donk-engine: %s tex=%s made=%s hand=%d freq=%.0f%% amt=%d",
            donk_reason, texture, hc.made_hand, hand_bucket,
            donk_freq * 100, amount,
        )
        return BotAction(
            action=Action(type=ActionType.RAISE, amount=amount),
            reasoning=(
                f"donk-engine: {donk_reason} tex={texture} "
                f"made={hc.made_hand} freq={donk_freq:.0%}"
            ),
        )

    # =================================================================
    # Float / probe engine (Phase 7)
    # =================================================================

    def _float_decision(
        self,
        state: GameState,
        valid: list[ActionType],
        hole: tuple,
        player,
        opp,
        bot_is_ip: bool,
        opp_bet: int,
        bot_bet: int,
        spr: float,
    ) -> BotAction | None:
        """Float/probe engine: IP cold-caller bets after opponent checks.

        Fires when: IP + not PFA + opponent checked + heads-up + turn/river.
        The idea: we called the flop C-bet in position, opponent checks
        the turn/river, and we probe (delayed float).

        Per Bencb masterclass: floating is calling with position advantage,
        planning to take the pot away on later streets.
        """
        # Only IP (floating = positional advantage exploitation)
        if not bot_is_ip:
            return None
        # Not facing a bet (opponent checked to us)
        if opp_bet > bot_bet:
            return None
        if self._is_pfa(state):
            return None  # PFA continuation is handled by C-bet engine
        # Only turn/river (flop is handled by initial call decision)
        if state.street not in (Street.TURN, Street.RIVER):
            return None
        # Only heads-up
        active_count = sum(
            1 for ps in state.seats
            if not ps.is_eliminated and (ps.is_active or ps.is_allin)
        )
        if active_count > 2:
            return None
        if ActionType.RAISE not in valid:
            return None

        hc = classify_hand_draws(
            (hole[0], hole[1]), list(state.community_cards),
        )
        hand_bucket = classify_hand(
            (hole[0], hole[1]), list(state.community_cards),
        )
        blocker = has_nut_blocker(
            (hole[0], hole[1]), state.community_cards,
        )

        probe_freq = 0.0
        probe_reason = ""

        if state.street == Street.TURN:
            # Turn probe: opponent checked → weakness signal
            # Value probes
            if hand_bucket >= 3:
                probe_freq = 0.65
                probe_reason = "probe-value"
            elif hc.made_hand in ("overpair", "top_pair"):
                probe_freq = 0.55
                probe_reason = "probe-tp-value"
            elif hc.made_hand == "mid_pair" and hc.has_any_draw:
                probe_freq = 0.35
                probe_reason = "probe-midpair+draw"
            # Semi-bluff probes
            elif hc.has_strong_draw:
                probe_freq = 0.50
                probe_reason = "probe-semi-bluff"
            elif hc.has_gutshot and hc.has_any_draw:
                probe_freq = 0.30
                probe_reason = "probe-draw"
            # Air probes (positional bluff)
            elif hand_bucket <= 1 and blocker:
                probe_freq = 0.30
                probe_reason = "probe-blocker-bluff"
            elif hand_bucket == 0:
                probe_freq = 0.18
                probe_reason = "probe-air"

        else:  # RIVER
            # River probe: opponent checked turn and river → very weak
            if hand_bucket >= 3:
                probe_freq = 0.70
                probe_reason = "river-probe-value"
            elif hc.made_hand in ("overpair", "top_pair"):
                probe_freq = 0.60
                probe_reason = "river-probe-tp"
            elif hc.made_hand == "mid_pair":
                probe_freq = 0.35
                probe_reason = "river-probe-thin"
            # River bluff probes (missed draws, blockers)
            elif hand_bucket <= 1 and blocker:
                probe_freq = 0.35
                probe_reason = "river-probe-blocker"
            elif hand_bucket == 0:
                probe_freq = 0.15
                probe_reason = "river-probe-air"

        if probe_freq <= 0:
            return None

        # Exploit adjustment: bluff more vs passive opponents
        opp_profile = self._profile_tracker.get_profile(opp.seat)
        exploit = ExploitAdjustments.get_adjustments(opp_profile)
        if hand_bucket <= 1:
            probe_freq *= exploit.get("bluff_mult", 1.0)

        # ICM + entry-stage modifier for bluff probes
        if probe_reason.endswith(("bluff", "air", "blocker")):
            icm_ctx = self._build_icm_ctx(state)
            probe_freq *= entry_stage_bluff_modifier(icm_ctx)
            probe_freq *= icm_tightness_modifier(icm_ctx)

        probe_freq = min(probe_freq, 0.75)

        if random.random() >= probe_freq:
            return None

        # Probe sizing: value = 50-75% pot, bluff = 60-80% pot
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        effective_pot = pot_total + street_bets

        if hand_bucket >= 2:
            size_frac = 0.55 + random.random() * 0.20  # 55-75%
        else:
            size_frac = 0.60 + random.random() * 0.20  # 60-80% (slightly bigger for bluffs)

        amount = state.current_bet + int(effective_pot * size_frac)
        min_raise_to = state.current_bet + state.min_raise
        max_raise_to = player.current_bet + player.stack
        amount = max(amount, min_raise_to)
        amount = min(amount, max_raise_to)

        # Commit threshold (with ICM check)
        if amount >= max_raise_to * 0.80 and ActionType.ALLIN in valid and hand_bucket >= 2:
            icm_ctx_fl = self._build_icm_ctx(state)
            if not icm_should_avoid_allin(icm_ctx_fl, hand_bucket):
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=max_raise_to),
                    reasoning=f"float-engine: {probe_reason} jam(committed)",
                )
            # ICM: cap bet size
            amount = min(amount, int(max_raise_to * 0.75))
            amount = max(amount, min_raise_to)

        logger.info(
            "float-engine: %s made=%s hand=%d freq=%.0f%% amt=%d",
            probe_reason, hc.made_hand, hand_bucket,
            probe_freq * 100, amount,
        )
        return BotAction(
            action=Action(type=ActionType.RAISE, amount=amount),
            reasoning=(
                f"float-engine: {probe_reason} made={hc.made_hand} "
                f"hand={hand_bucket} freq={probe_freq:.0%}"
            ),
        )

    # =================================================================
    # Fallback strategy
    # =================================================================

    def _fallback_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player,
        opp_combos: list[tuple[Card, Card]] | None = None,
    ) -> BotAction:
        """Polarized fallback strategy with two bet-sizing lines.

        TWO BETTING LINES (same size used for value AND bluffs in each line):
        - Polar line (overbet 100-150% pot):
            Value: top 5% (nuts/near-nuts)
            Bluffs: bottom 15% + nut blocker hands
        - Merged line (30-75% pot):
            Value: top 5-30% (medium-strong)

        This makes each bet size contain both value and bluffs,
        so opponents cannot deduce hand strength from sizing.

        FACING A BET: pot-odds gated call/raise/fold.

        When opp_combos is provided, percentile is computed against
        the opponent's actual range (much more accurate than vs random).
        """
        cards = (hole[0], hole[1])
        community = state.community_cards

        # Use range-based percentile when opponent combos are available
        if opp_combos and len(opp_combos) >= 3:
            pct = range_hand_percentile(cards, community, opp_combos)
            pct_src = "range"
        else:
            pct = board_hand_percentile(cards, community)
            pct_src = "board"

        blocker = has_nut_blocker(cards, community)
        logger.info(
            "cfr2-fallback: street=%s pct=%.2f(%s, %d combos) blocker=%s",
            state.street.value, pct, pct_src,
            len(opp_combos) if opp_combos else 0, blocker,
        )

        # Calculate pot odds and SPR
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        effective_pot = pot_total + street_bets
        to_call = state.current_bet - player.current_bet
        facing_bet = to_call > 0

        if facing_bet and to_call > 0:
            pot_odds = to_call / (effective_pot + to_call)
        else:
            pot_odds = 0.0

        spr = player.stack / max(effective_pot, 1)
        roll = random.random()

        # Street-specific aggression (more bluffs on flop, fewer on river)
        street = state.street
        if street == Street.FLOP:
            bluff_freq = 0.30      # bluff 30% of the time with bluff candidates
            blocker_freq = 0.35    # blocker bluff frequency
            polar_freq = 0.50      # use polar line 50% for nuts
        elif street == Street.TURN:
            bluff_freq = 0.22
            blocker_freq = 0.28
            polar_freq = 0.55
        else:  # RIVER
            bluff_freq = 0.18
            blocker_freq = 0.25
            polar_freq = 0.60

        # Dynamic bluff modifier: entry stage + bb depth
        icm_ctx = self._build_icm_ctx(state)
        entry_bluff_mod = entry_stage_bluff_modifier(icm_ctx)
        bluff_freq *= entry_bluff_mod
        blocker_freq *= entry_bluff_mod

        # ICM tightness: reduce overall aggression post-registration
        icm_tight = icm_tightness_modifier(icm_ctx)
        if icm_tight < 1.0:
            bluff_freq *= icm_tight
            blocker_freq *= icm_tight

        # Fix 3: Multi-street bluff penalty in fallback
        prev_bluffs = len(self._bluff_streets)
        if prev_bluffs >= 2:
            bluff_freq *= 0.05   # already bluffed 2 streets → almost never
            blocker_freq *= 0.10
        elif prev_bluffs == 1:
            bluff_freq *= 0.30   # bluffed 1 street → much less
            blocker_freq *= 0.40

        # =============================================================
        # FACING A BET
        # =============================================================
        if facing_bet:
            # Pot-committed (SPR < 1.5) + decent hand → shove
            if spr < 1.5 and pct >= 0.65 and ActionType.ALLIN in valid:
                # ICM check: only shove if not blocked
                hand_bucket_fb = 3 if pct >= 0.80 else (2 if pct >= 0.65 else 1)
                if not icm_should_avoid_allin(icm_ctx, hand_bucket_fb):
                    return BotAction(
                        action=Action(type=ActionType.ALLIN,
                                      amount=player.current_bet + player.stack),
                        reasoning=f"fb: committed pct={pct:.2f} spr={spr:.1f}",
                    )

            # Top 5%: raise back with polar sizing
            if pct >= 0.95 and ActionType.RAISE in valid and roll < 0.55:
                amount = self._calc_raise_polar(state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"fb: polar-raise pct={pct:.2f}",
                )

            # Top 10%: raise back with merged sizing
            if pct >= 0.90 and pct >= pot_odds + 0.20:
                if ActionType.RAISE in valid and roll < 0.45:
                    amount = self._calc_raise_merged(state, player)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=amount),
                        reasoning=f"fb: merge-raise pct={pct:.2f}",
                    )
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"fb: pct={pct:.2f} call",
                    )

            # Pot-odds gated call
            margin = 0.08 if pct >= 0.65 else 0.04
            if pct >= pot_odds + margin:
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"fb: pct={pct:.2f} > odds={pot_odds:.2f}",
                    )

            # Nut blocker → occasional bluff-raise vs bet
            if blocker and pct < 0.40 and ActionType.RAISE in valid:
                if roll < blocker_freq * 0.5:  # less frequent vs a bet
                    self._bluff_streets.add(state.street.value)  # Fix 3
                    amount = self._calc_raise_polar(state, player)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=amount),
                        reasoning=f"fb: blocker-blfraise pct={pct:.2f}",
                    )

            # Fold (or check if somehow possible)
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"fb: pct={pct:.2f} check",
                )
            return BotAction(
                action=Action(type=ActionType.FOLD),
                reasoning=f"fb: pct={pct:.2f} fold < odds={pot_odds:.2f}",
            )

        # =============================================================
        # NOT FACING A BET — choose betting line or check
        # =============================================================

        # --- POLAR LINE: top 5% value + bottom bluffs → overbet ---
        if pct >= 0.95 and ActionType.RAISE in valid:
            if roll < polar_freq:
                amount = self._calc_raise_polar(state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"fb: polar-val pct={pct:.2f}",
                )
            # Slowplay the rest of the time
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"fb: slowplay pct={pct:.2f}",
                )

        # --- MERGED LINE: top 5-30% → medium bet for value ---
        if pct >= 0.70 and ActionType.RAISE in valid:
            if roll < 0.70:  # bet 70%, check 30%
                amount = self._calc_raise_merged(state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"fb: merge-val pct={pct:.2f}",
                )
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"fb: pct={pct:.2f} check",
                )

        # --- CHECK RANGE: middle 15-70% ---
        # (too weak to value bet, too strong to bluff — just check)
        if pct >= 0.15:
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"fb: pct={pct:.2f} check",
                )

        # --- BLUFF RANGE ---

        # Nut blocker bluffs (mid-bottom range, not necessarily the worst)
        # These hands block opponent's nuts → good bluff candidates
        if blocker and pct < 0.50 and ActionType.RAISE in valid:
            if roll < blocker_freq:
                self._bluff_streets.add(state.street.value)  # Fix 3
                amount = self._calc_raise_polar(state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"fb: blocker-blf pct={pct:.2f}",
                )

        # Pure bluffs with bottom range (paired with polar value line)
        if pct < 0.15 and ActionType.RAISE in valid:
            if roll < bluff_freq:
                self._bluff_streets.add(state.street.value)  # Fix 3
                amount = self._calc_raise_polar(state, player)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"fb: polar-blf pct={pct:.2f}",
                )

        # Default: check or fold
        return self._default_action(
            valid, f"fb: pct={pct:.2f}",
        )

    # --- Bet sizing helpers ---

    @staticmethod
    def _calc_raise_polar(state: GameState, player) -> int:
        """Polar overbet: 100-150% pot (for nuts + bluffs)."""
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        effective_pot = pot_total + street_bets

        multiplier = 1.0 + random.random() * 0.5  # 100-150%

        min_raise_to = state.current_bet + state.min_raise
        raise_to = int(state.current_bet + effective_pot * multiplier)
        raise_to = max(raise_to, min_raise_to)

        max_raise_to = player.current_bet + player.stack
        raise_to = min(raise_to, max_raise_to)
        return raise_to

    @staticmethod
    def _calc_raise_merged(state: GameState, player) -> int:
        """Merged value bet: 30-75% pot (for medium-strong hands)."""
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        effective_pot = pot_total + street_bets

        multiplier = 0.30 + random.random() * 0.45  # 30-75%

        min_raise_to = state.current_bet + state.min_raise
        raise_to = int(state.current_bet + effective_pot * multiplier)
        raise_to = max(raise_to, min_raise_to)

        max_raise_to = player.current_bet + player.stack
        raise_to = min(raise_to, max_raise_to)
        return raise_to

    def _default_action(self, valid: list[ActionType], reasoning: str) -> BotAction:
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK), reasoning=reasoning)
        if ActionType.FOLD in valid:
            return BotAction(action=Action(type=ActionType.FOLD), reasoning=reasoning)
        return BotAction(action=Action(type=valid[0], amount=0), reasoning=reasoning)

    def _display_name(self) -> str:
        return "CFR2 Bot (Lv6)"

    def _description(self) -> str:
        return "Real-time subgame solving with preflop range tables."
