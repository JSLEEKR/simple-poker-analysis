"""Opponent profiling system for exploitative adjustments.

Tracks per-opponent statistics across hands and classifies player types.
Stats are only used for adjustments when sample size is sufficient (200+).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Minimum hands before profile-based adjustments kick in
MIN_SAMPLE_FOR_EXPLOIT = 50
MIN_SAMPLE_FOR_TYPE = 20


@dataclass
class VillainProfile:
    """Per-opponent statistics and classification."""

    seat: int = 0

    # Counters (raw)
    hands_dealt: int = 0
    vpip_count: int = 0        # Voluntarily Put $ In Pot (call or raise preflop)
    pfr_count: int = 0         # Pre-Flop Raise count
    three_bet_opps: int = 0    # Opportunities to 3bet
    three_bet_count: int = 0   # Times actually 3bet
    fold_to_3bet_opps: int = 0
    fold_to_3bet_count: int = 0
    cbet_flop_opps: int = 0
    cbet_flop_count: int = 0
    cbet_turn_opps: int = 0
    cbet_turn_count: int = 0
    fold_to_cbet_opps: int = 0
    fold_to_cbet_count: int = 0
    bb_defend_opps: int = 0    # BB facing open raise
    bb_defend_count: int = 0   # BB calls or raises

    # Aggression tracking
    bets_and_raises: int = 0
    calls: int = 0
    checks: int = 0

    # Showdown tracking
    went_to_showdown: int = 0
    won_at_showdown: int = 0

    @property
    def vpip(self) -> float:
        return self.vpip_count / max(self.hands_dealt, 1)

    @property
    def pfr(self) -> float:
        return self.pfr_count / max(self.hands_dealt, 1)

    @property
    def three_bet_pct(self) -> float:
        return self.three_bet_count / max(self.three_bet_opps, 1)

    @property
    def fold_to_3bet(self) -> float:
        return self.fold_to_3bet_count / max(self.fold_to_3bet_opps, 1)

    @property
    def cbet_flop(self) -> float:
        return self.cbet_flop_count / max(self.cbet_flop_opps, 1)

    @property
    def cbet_turn(self) -> float:
        return self.cbet_turn_count / max(self.cbet_turn_opps, 1)

    @property
    def fold_to_cbet(self) -> float:
        return self.fold_to_cbet_count / max(self.fold_to_cbet_opps, 1)

    @property
    def bb_defense_pct(self) -> float:
        return self.bb_defend_count / max(self.bb_defend_opps, 1)

    @property
    def aggression_factor(self) -> float:
        """AF = (bets+raises) / calls. Higher = more aggressive."""
        return self.bets_and_raises / max(self.calls, 1)

    @property
    def player_type(self) -> str:
        """Auto-classify player type based on stats.

        Requires MIN_SAMPLE_FOR_TYPE hands for classification.
        """
        if self.hands_dealt < MIN_SAMPLE_FOR_TYPE:
            return "UNKNOWN"

        vpip = self.vpip
        pfr = self.pfr
        af = self.aggression_factor

        # FISH: loose-passive (high VPIP, low PFR, low AF)
        if vpip > 0.40 and pfr < 0.15:
            return "FISH"
        # CALLING_STATION: loose-passive but calls a lot
        if vpip > 0.35 and af < 1.5:
            return "FISH"
        # WEAK_REG: plays too many hands but with some aggression
        if vpip > 0.30 and pfr > 0.15:
            return "WEAK_REG"
        # NIT: ultra-tight
        if vpip < 0.18 and pfr < 0.14:
            return "NIT"
        # SOLID_REG: balanced
        if 0.20 <= vpip <= 0.28 and 0.16 <= pfr <= 0.24:
            return "SOLID_REG"
        # CRUSHER: tight-aggressive with high AF
        if 0.22 <= vpip <= 0.26 and af >= 3.0:
            return "CRUSHER"

        return "WEAK_REG"

    @property
    def has_exploit_sample(self) -> bool:
        return self.hands_dealt >= MIN_SAMPLE_FOR_EXPLOIT


class ExploitAdjustments:
    """Compute exploitative adjustments based on villain profiles.

    Based on Bencb masterclass exploitative rules.
    Only applies when sufficient sample size is available.
    """

    @staticmethod
    def get_adjustments(profile: VillainProfile) -> dict[str, float]:
        """Return a dict of exploitative adjustment multipliers.

        Keys:
            '3bet_bluff_mult': multiply 3bet bluff frequency by this
            'flop_call_mult': multiply flop call frequency by this
            'steal_mult': multiply steal attempt frequency by this
            'bluff_mult': multiply overall bluff frequency by this
            'cbet_defend_mult': multiply C-bet defense (call/raise) frequency
        """
        adj: dict[str, float] = {
            "3bet_bluff_mult": 1.0,
            "flop_call_mult": 1.0,
            "steal_mult": 1.0,
            "bluff_mult": 1.0,
            "cbet_defend_mult": 1.0,
        }

        if not profile.has_exploit_sample:
            return adj

        # Rule 1: fold_to_3bet > 60% → expand 3bet bluffs
        if profile.fold_to_3bet_opps >= 30 and profile.fold_to_3bet > 0.60:
            adj["3bet_bluff_mult"] = 1.50
            logger.debug(
                "exploit: seat=%d fold_to_3bet=%.0f%% -> 3bet_bluff x1.5",
                profile.seat, profile.fold_to_3bet * 100,
            )

        # Rule 2: High flop cbet but low turn cbet → call flop more
        if (
            profile.cbet_flop_opps >= 20
            and profile.cbet_flop > 0.70
            and profile.cbet_turn_opps >= 10
            and profile.cbet_turn < 0.40
        ):
            adj["flop_call_mult"] = 1.40
            logger.debug(
                "exploit: seat=%d cbet_flop=%.0f%% cbet_turn=%.0f%% -> flop_call x1.4",
                profile.seat,
                profile.cbet_flop * 100,
                profile.cbet_turn * 100,
            )

        # Rule 3: BB defense < 30% → steal more
        if profile.bb_defend_opps >= 30 and profile.bb_defense_pct < 0.30:
            adj["steal_mult"] = 1.40
            logger.debug(
                "exploit: seat=%d bb_def=%.0f%% -> steal x1.4",
                profile.seat, profile.bb_defense_pct * 100,
            )

        # Rule 4: Tight-passive → increase bluff frequency
        ptype = profile.player_type
        if ptype == "NIT" or (ptype == "FISH" and profile.aggression_factor < 1.0):
            adj["bluff_mult"] = 1.30
            logger.debug(
                "exploit: seat=%d type=%s AF=%.1f -> bluff x1.3",
                profile.seat, ptype, profile.aggression_factor,
            )

        # Rule 5: Low fold-to-cbet → don't bluff, value bet more
        if profile.fold_to_cbet_opps >= 20 and profile.fold_to_cbet < 0.30:
            adj["bluff_mult"] *= 0.60
            adj["cbet_defend_mult"] = 0.80  # tighter against their bets too
            logger.debug(
                "exploit: seat=%d fold_to_cbet=%.0f%% -> bluff x0.6",
                profile.seat, profile.fold_to_cbet * 100,
            )

        # Rule 6: 3bet < 4% → fold low pairs and suited connectors to their 3bet
        if (
            profile.three_bet_opps >= 30
            and profile.three_bet_pct < 0.04
        ):
            adj["3bet_bluff_mult"] *= 0.50  # don't 3bet bluff them
            logger.debug(
                "exploit: seat=%d 3bet=%.1f%% -> respect their 3bets",
                profile.seat, profile.three_bet_pct * 100,
            )

        return adj


class ProfileTracker:
    """Tracks villain profiles across a tournament session.

    Usage:
        tracker = ProfileTracker()
        tracker.record_preflop(seat, action_type, position, context)
        tracker.record_postflop(seat, action_type, street, context)
        profile = tracker.get_profile(seat)
        adjustments = ExploitAdjustments.get_adjustments(profile)
    """

    def __init__(self) -> None:
        self._profiles: dict[int, VillainProfile] = {}

    def get_profile(self, seat: int) -> VillainProfile:
        if seat not in self._profiles:
            self._profiles[seat] = VillainProfile(seat=seat)
        return self._profiles[seat]

    def new_hand(self, active_seats: list[int]) -> None:
        """Called at the start of each hand to increment hands_dealt."""
        for seat in active_seats:
            self.get_profile(seat).hands_dealt += 1

    def record_preflop(
        self,
        seat: int,
        action_type: str,
        position: str,
        *,
        is_first_raiser: bool = False,
        facing_3bet: bool = False,
        facing_open: bool = False,
        has_3bet_opp: bool = False,
    ) -> None:
        """Record a preflop action for profiling."""
        p = self.get_profile(seat)

        # VPIP: any voluntary action (call or raise, not blinds)
        if action_type in ("call", "raise", "allin"):
            p.vpip_count += 1

        # PFR: any raise preflop
        if action_type in ("raise", "allin") and is_first_raiser:
            p.pfr_count += 1

        # 3bet tracking
        if has_3bet_opp:
            p.three_bet_opps += 1
            if action_type in ("raise", "allin"):
                p.three_bet_count += 1

        # Fold to 3bet
        if facing_3bet:
            p.fold_to_3bet_opps += 1
            if action_type == "fold":
                p.fold_to_3bet_count += 1

        # BB defense
        if position == "BB" and facing_open:
            p.bb_defend_opps += 1
            if action_type in ("call", "raise", "allin"):
                p.bb_defend_count += 1

    def record_postflop(
        self,
        seat: int,
        action_type: str,
        street: str,
        *,
        is_pfa: bool = False,
        facing_cbet: bool = False,
    ) -> None:
        """Record a postflop action for profiling."""
        p = self.get_profile(seat)

        # Aggression tracking
        if action_type in ("raise", "allin"):
            p.bets_and_raises += 1
        elif action_type == "call":
            p.calls += 1
        elif action_type == "check":
            p.checks += 1

        # C-bet tracking (PFA bets on flop)
        if is_pfa and street == "flop":
            p.cbet_flop_opps += 1
            if action_type in ("raise", "allin"):  # bet = raise in engine
                p.cbet_flop_count += 1

        if is_pfa and street == "turn":
            p.cbet_turn_opps += 1
            if action_type in ("raise", "allin"):
                p.cbet_turn_count += 1

        # Fold to C-bet
        if facing_cbet:
            p.fold_to_cbet_opps += 1
            if action_type == "fold":
                p.fold_to_cbet_count += 1

    def record_showdown(self, seat: int, won: bool) -> None:
        """Record showdown result."""
        p = self.get_profile(seat)
        p.went_to_showdown += 1
        if won:
            p.won_at_showdown += 1
