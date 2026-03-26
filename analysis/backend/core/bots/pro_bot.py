"""Pro Bot - "Fox": Balanced, exploitative, position-aware strategy.

Features:
- Exact outs-based equity with bucket-filtered opponent range
- Position-specific preflop ranges (loose1: UTG5/CO3/BTN3)
- Structured 3-bet/4-bet defense with value/bluff separation
- BB defense (wide) and SB 3-bet-or-fold strategy
- Opponent profiling via ProfileTracker + ExploitAdjustments
- Board texture-aware c-bet sizing and frequency
- Per-street bluff decay, multiway awareness, 3-bet pot detection
- Full HandClassification usage (made_hand, draw_count, overcards)
"""

from __future__ import annotations

import random
from typing import Any

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.bots.draw_detection import classify_hand_draws
from backend.core.bots.hand_strength import (
    board_hand_percentile,
    exact_outs_equity,
    get_preflop_bucket,
    has_nut_blocker,
)
from backend.core.bots.villain_profile import (
    ExploitAdjustments,
    ProfileTracker,
)
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState, Street
from backend.core.solver.board_texture import classify_board

# ── Position-specific opening thresholds (legacy fallback, overridden by params) ──
_OPEN_THRESHOLDS: dict[str, int] = {
    "UTG": 5, "UTG+1": 5, "UTG+2": 4,
    "MP": 4, "HJ": 4, "CO": 3,
    "BTN": 3, "SB": 4, "BB": 4,
    "BTN/SB": 4,
}

# ── Position-specific calling range vs a single open raise ───────────────
_CALL_VS_OPEN: dict[str, int] = {
    "UTG": 6, "UTG+1": 6, "UTG+2": 6,
    "MP": 5, "HJ": 5, "CO": 5,
    "BTN": 5, "SB": 6, "BB": 4,
    "BTN/SB": 5,
}

DEFAULT_PARAMS: dict[str, Any] = {
    # Preflop sizing
    "premium_raise_mult": 3.0,
    "standard_raise_mult": 2.5,
    # 3-bet / 4-bet structure
    "3bet_bluff_freq": 0.12,
    "4bet_bluff_freq": 0.08,
    "bb_defend_threshold": 4,
    "continue_vs_3bet": 5,
    # Postflop core
    "cbet_freq": 0.60,
    "cbet_bluff_freq": 0.25,
    "cbet_size_mult": 0.55,
    "semi_bluff_freq": 0.40,
    "check_raise_value_freq": 0.12,
    "check_raise_bluff_freq": 0.05,
    # Hand strength thresholds
    "monster_threshold": 0.80,
    "strong_threshold": 0.65,
    "medium_threshold": 0.40,
    "fold_threshold": 0.22,
    # Sizing
    "value_bet_mult": 0.80,
    "overbet_mult": 1.5,
    "river_bluff_freq": 0.10,
    "river_bluff_mult": 0.60,
    # Board texture
    "dry_cbet_size": 0.33,
    "wet_cbet_size": 0.70,
    "dry_cbet_freq_bonus": 0.10,
    "wet_cbet_freq_penalty": 0.15,
    # Exploit
    "exploit_weight": 1.0,
    "multiway_bluff_penalty": 0.20,
    "turn_bluff_decay": 0.75,
    "river_bluff_decay": 0.50,
    # Hand classification
    "combo_draw_raise_freq": 0.70,
    "overcards_continue_freq": 0.30,
    # ── Experimental features (off by default) ──
    "use_pot_odds": False,
    "use_ip_oop": False,
    "use_barrel_plan": False,
    "use_river_thin_value": False,
    "use_backdoor_bluff": False,
    "use_medium_fold_big": False,
    # ── Position open thresholds (overridable) ──
    "open_utg": 5, "open_utg1": 5, "open_utg2": 4,
    "open_mp": 4, "open_hj": 4, "open_co": 3,
    "open_btn": 3, "open_sb": 4, "open_bb": 4,
}


def _ehs_bonus(made_hand: str) -> float:
    """Additive EHS bonus for strong made hands."""
    bonuses = {
        "set": 0.10, "two_pair": 0.07, "overpair": 0.05,
        "top_pair": 0.03, "mid_pair": 0.0, "low_pair": 0.0,
        "high_card": 0.0,
    }
    return bonuses.get(made_hand, 0.0)


class ProBot(BaseBot):
    """Fox: Balanced, exploitative, position-aware strategy."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._was_preflop_raiser = False
        self._last_hand_number = -1
        self._last_profiled_hand = -1
        self._profile_tracker = ProfileTracker()
        self._streets_bet: int = 0  # for barrel planning
        self._last_barrel_hand: int = -1
        self.params: dict[str, Any] = dict(DEFAULT_PARAMS)
        if self.config.custom_params:
            self.params.update(self.config.custom_params)

    # ── Position helper (for IP/OOP experiment) ─────────────────────

    def _is_in_position(self, state: GameState) -> bool:
        """Check if we act last among active players postflop."""
        active_seats = [
            ps.seat for ps in state.seats
            if ps.is_active and not ps.is_eliminated
        ]
        if not active_seats:
            return False
        # Postflop order: seats after dealer act later = more IP
        dealer = state.dealer_seat
        ordered = sorted(active_seats, key=lambda s: (s - dealer) % len(state.seats))
        return ordered[-1] == self.seat

    # ── Action history ───────────────────────────────────────────────

    def _get_action_history(self) -> list[dict]:
        return getattr(self, "_action_history", None) or []

    # ── Preflop context (raise-level tracking) ───────────────────────

    def _get_preflop_context(self) -> dict[str, int]:
        """Parse action history to determine raise count and our involvement."""
        history = self._get_action_history()
        total_raises = 0
        my_raises = 0
        for a in history:
            if a.get("street") != "preflop":
                continue
            if a["action_type"] in ("raise", "allin"):
                total_raises += 1
                if a["seat_number"] == self.seat:
                    my_raises += 1
        return {"raise_count": total_raises, "my_raises": my_raises}

    @staticmethod
    def _is_good_3bet_bluff(hole: tuple) -> bool:
        """A2s-A5s (Ace blocker), suited connectors 54s-T9s, one-gappers 75s-T8s."""
        hi = max(hole[0].rank, hole[1].rank)
        lo = min(hole[0].rank, hole[1].rank)
        if hole[0].suit != hole[1].suit:
            return False
        if hi == 14 and lo <= 5:
            return True
        if hi - lo == 1 and 5 <= lo <= 9:
            return True
        if hi - lo == 2 and 5 <= lo <= 8:
            return True
        return False

    @staticmethod
    def _is_4bet_bluff_hand(hole: tuple) -> bool:
        """A5s, A4s — Ace blocker + wheel straight equity."""
        hi = max(hole[0].rank, hole[1].rank)
        lo = min(hole[0].rank, hole[1].rank)
        return hi == 14 and lo in (4, 5) and hole[0].suit == hole[1].suit

    # ── Opponent profiling ───────────────────────────────────────────

    def _update_profiles(self, state: GameState) -> None:
        history = self._get_action_history()
        if not history:
            return
        current_hand = state.hand_number
        if current_hand <= self._last_profiled_hand:
            return
        self._last_profiled_hand = current_hand

        active_seats = [ps.seat for ps in state.seats if not ps.is_eliminated]
        self._profile_tracker.new_hand(active_seats)

        preflop = [a for a in history if a.get("street") == "preflop"]
        raise_count = 0
        first_raiser_seat = None
        for a in preflop:
            seat_num = a["seat_number"]
            if seat_num == self.seat:
                continue
            if seat_num < 1 or seat_num > len(state.seats):
                continue
            pos = state.seats[seat_num - 1].position
            action_type = a["action_type"]
            is_first_raiser = action_type in ("raise", "allin") and raise_count == 0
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

        for street_name in ("flop", "turn", "river"):
            street_actions = [a for a in history if a.get("street") == street_name]
            for a in street_actions:
                seat_num = a["seat_number"]
                if seat_num == self.seat:
                    continue
                self._profile_tracker.record_postflop(
                    seat_num, a["action_type"], street_name,
                    is_pfa=(seat_num == first_raiser_seat),
                )

    def _get_opponent_exploit(self, state: GameState) -> dict[str, float]:
        """Exploit adjustments for the primary opponent."""
        opp_seat = self._find_primary_opponent(state)
        if opp_seat is None:
            return {}
        profile = self._profile_tracker.get_profile(opp_seat)
        adj = ExploitAdjustments.get_adjustments(profile)

        ptype = profile.player_type
        if ptype == "FISH":
            adj["bluff_mult"] = adj.get("bluff_mult", 1.0) * 0.40
            adj["value_mult"] = 1.30
        elif ptype == "NIT":
            adj["bluff_mult"] = adj.get("bluff_mult", 1.0) * 2.00
            adj["steal_mult"] = adj.get("steal_mult", 1.0) * 2.00
            adj["respect_mult"] = 1.50
        elif ptype == "CALLING_STATION":
            adj["bluff_mult"] = adj.get("bluff_mult", 1.0) * 0.30
            adj["value_mult"] = 1.40
        elif ptype == "WEAK_REG":
            adj["bluff_mult"] = adj.get("bluff_mult", 1.0) * 0.70
            adj["value_mult"] = 1.15

        # Early read from raw stats (20+ hands, type still UNKNOWN)
        if profile.hands_dealt >= 20 and ptype == "UNKNOWN":
            vpip = profile.vpip
            af = profile.aggression_factor
            if vpip > 0.40:
                adj["bluff_mult"] = adj.get("bluff_mult", 1.0) * 0.40
                adj["value_mult"] = 1.30
            elif vpip < 0.12:
                adj["bluff_mult"] = adj.get("bluff_mult", 1.0) * 1.80
                adj["steal_mult"] = adj.get("steal_mult", 1.0) * 1.80
                adj["respect_mult"] = 1.40
            elif vpip < 0.20:
                adj["bluff_mult"] = adj.get("bluff_mult", 1.0) * 1.40
                adj["steal_mult"] = adj.get("steal_mult", 1.0) * 1.40
            if af > 3.0 and profile.hands_dealt >= 30:
                adj["bluff_mult"] = adj.get("bluff_mult", 1.0) * 0.70

        return adj

    def _find_primary_opponent(self, state: GameState) -> int | None:
        if state.current_bet > 0:
            for ps in state.seats:
                if ps.seat != self.seat and ps.is_active and not ps.is_eliminated:
                    if ps.current_bet == state.current_bet and ps.current_bet > 0:
                        return ps.seat
        for ps in state.seats:
            if ps.seat != self.seat and ps.is_active and not ps.is_eliminated:
                return ps.seat
        return None

    # ── Board texture ────────────────────────────────────────────────

    def _get_board_texture(self, community: tuple) -> dict[str, Any]:
        if len(community) < 3:
            return {"is_wet": False, "is_dry": True, "is_paired": False,
                    "is_high": False, "texture": "unknown"}
        texture = classify_board(list(community))
        is_wet = "mono" in texture or "conn" in texture
        is_dry = "rainbow" in texture and ("dry" in texture or "gap" in texture)
        return {
            "is_wet": is_wet,
            "is_dry": is_dry and not is_wet,
            "is_paired": "paired" in texture,
            "is_high": "high" in texture,
            "texture": texture,
        }

    def _texture_cbet_size(self, board: dict[str, Any]) -> float:
        p = self.params
        if board["is_dry"]:
            return p["dry_cbet_size"]
        if board["is_wet"]:
            return p["wet_cbet_size"]
        return p["cbet_size_mult"]

    def _texture_cbet_freq(self, board: dict[str, Any]) -> float:
        p = self.params
        base = p["cbet_freq"]
        if board["is_dry"]:
            base += p["dry_cbet_freq_bonus"]
        elif board["is_wet"]:
            base -= p["wet_cbet_freq_penalty"]
        if board["is_high"]:
            base += 0.05
        return max(0.0, min(1.0, base))

    # ── Equity computation (exhaustive search + outs-based) ────────────

    def _compute_ehs(self, hole: tuple, community: tuple) -> float:
        """Compute hand equity via exact enumeration + outs-based estimation.

        Flop/Turn: enumerate opponent combos (bucket 2+), group by rank,
                   count outs per group, apply rule of 4/2.
        River: exact enumeration (board_hand_percentile).
        """
        return exact_outs_equity((hole[0], hole[1]), tuple(community))

    # ── Main decision ────────────────────────────────────────────────

    def decide_action(self, state: GameState) -> BotAction:
        if state.hand_number != self._last_hand_number:
            self._was_preflop_raiser = False
            self._last_hand_number = state.hand_number

        self._update_profiles(state)

        valid = self.get_valid_actions(state)
        if not valid:
            return BotAction(action=Action(type=ActionType.FOLD, amount=0),
                             reasoning="no valid actions")

        player = state.seats[self.seat - 1]
        hole = player.hole_cards
        if not hole or len(hole) < 2:
            return self._default_action(valid, "no hole cards")

        if state.street == Street.PREFLOP:
            ctx = self._get_preflop_context()
            result = self._preflop_decision(state, valid, hole, player, ctx)
            if result.action.type in (ActionType.RAISE, ActionType.ALLIN):
                self._was_preflop_raiser = True
            return result
        result = self._postflop_decision(state, valid, hole, player)
        # EXP: Track barrels for barrel planning
        if self.params.get("use_barrel_plan"):
            if result.action.type in (ActionType.RAISE, ActionType.ALLIN):
                self._streets_bet += 1
        return result

    # ══════════════════════════════════════════════════════════════════
    # PREFLOP — structured by raise level
    # ══════════════════════════════════════════════════════════════════

    def _preflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object, ctx: dict,
    ) -> BotAction:
        bucket = get_preflop_bucket(hole[0], hole[1])
        position = player.position
        raise_count = ctx["raise_count"]

        # ── Short-stack push/fold mode (<20BB) ────────────────────────
        stack_bb = player.stack / max(state.big_blind, 1)
        if stack_bb < 20:
            return self._short_stack_preflop(
                state, valid, hole, player, bucket, position, stack_bb)

        if raise_count == 0:
            return self._preflop_open(state, valid, hole, player, bucket, position)
        elif raise_count == 1:
            return self._preflop_vs_open(state, valid, hole, player, bucket, position)
        elif raise_count == 2:
            return self._preflop_vs_3bet(state, valid, hole, player, bucket, position)
        else:
            return self._preflop_vs_4bet_plus(state, valid, hole, player, bucket, position)

    # ── Short-stack push/fold ─────────────────────────────────────────

    def _short_stack_preflop(
        self, _state: GameState, valid: list[ActionType],
        hole: tuple, player: object, bucket: int, position: str,
        stack_bb: float,
    ) -> BotAction:
        """With <20BB, use push/fold strategy — no flat calling."""
        late_pos = position in ("BTN", "CO", "SB", "BTN/SB")

        # Very short (<10BB): push wide
        if stack_bb < 10:
            shove_thresh = 3 if late_pos else 4
        else:
            # 10-20BB: tighter push range
            shove_thresh = 4 if late_pos else 5

        if bucket >= shove_thresh:
            if ActionType.ALLIN in valid:
                return BotAction(
                    action=Action(type=ActionType.ALLIN,
                                  amount=player.current_bet + player.stack),
                    reasoning=f"fox: short-stack shove {stack_bb:.0f}BB (b={bucket})")
            if ActionType.RAISE in valid:
                amount = player.current_bet + player.stack
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fox: short-stack push {stack_bb:.0f}BB (b={bucket})")

        # With premium, always shove regardless of threshold
        if bucket >= 7:
            if ActionType.ALLIN in valid:
                return BotAction(
                    action=Action(type=ActionType.ALLIN,
                                  amount=player.current_bet + player.stack),
                    reasoning=f"fox: premium shove {stack_bb:.0f}BB (b={bucket})")

        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"fox: short-stack check (b={bucket})")
        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"fox: short-stack fold {stack_bb:.0f}BB (b={bucket})")

    # ── Unopened pot: open raise with position-aware range ────────────

    def _preflop_open(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object, bucket: int, position: str,
    ) -> BotAction:
        p = self.params
        exploit = self._get_opponent_exploit(state)
        ew = p["exploit_weight"]

        _pos_key_map = {
            "UTG": "open_utg", "UTG+1": "open_utg1", "UTG+2": "open_utg2",
            "MP": "open_mp", "HJ": "open_hj", "CO": "open_co",
            "BTN": "open_btn", "SB": "open_sb", "BB": "open_bb",
        }
        param_key = _pos_key_map.get(position)
        open_thresh = p.get(param_key, _OPEN_THRESHOLDS.get(position, 5)) if param_key else _OPEN_THRESHOLDS.get(position, 5)

        # Steal wider vs tight opponents (NIT BB, etc.)
        steal_mult = exploit.get("steal_mult", 1.0)
        if ew > 0 and steal_mult > 1.5 and position in ("BTN", "CO", "HJ"):
            open_thresh = max(1, open_thresh - 2)
        elif ew > 0 and steal_mult > 1.0 and position in ("BTN", "CO"):
            open_thresh = max(1, open_thresh - 1)

        if bucket < open_thresh:
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fox: trash {position} (b={bucket})")
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"fox: fold {position} (b={bucket})")

        # Open raise
        if ActionType.RAISE in valid:
            mult = p["premium_raise_mult"] if bucket >= 7 else p["standard_raise_mult"]
            amount = self._raise_amount(state, player, mult)
            return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                             reasoning=f"fox: open {position} (b={bucket})")

        if ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL),
                             reasoning=f"fox: limp {position} (b={bucket})")
        return self._default_action(valid, f"fox: open fallback (b={bucket})")

    # ── Facing single open: 3-bet value/bluff, call, or fold ─────────

    def _preflop_vs_open(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object, bucket: int, position: str,
    ) -> BotAction:
        p = self.params
        exploit = self._get_opponent_exploit(state)
        ew = p["exploit_weight"]

        # ─ 1. Always 3-bet premium (AA, KK, QQ, AKs = bucket 7) ─
        if bucket >= 7:
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, 3.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fox: 3bet value {position} (b={bucket})")

        # ─ 2. 3-bet strong (JJ, TT, AKo, AQs = bucket 6) ~40% ─
        if bucket >= 6:
            freq = 0.40
            freq *= 1.0 + (exploit.get("3bet_bluff_mult", 1.0) - 1.0) * ew
            if ActionType.RAISE in valid and random.random() < freq:
                amount = self._raise_amount(state, player, 3.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fox: 3bet strong {position} (b={bucket})")

        # ─ 3. 3-bet bluff (A2s-A5s, suited connectors) ─
        if self._is_good_3bet_bluff(hole):
            bluff_freq = p["3bet_bluff_freq"]
            bluff_freq *= 1.0 + (exploit.get("3bet_bluff_mult", 1.0) - 1.0) * ew
            if position == "SB":
                bluff_freq *= 1.5  # SB prefers 3-bet (OOP, take control)
            if ActionType.RAISE in valid and random.random() < bluff_freq:
                amount = self._raise_amount(state, player, 3.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fox: 3bet bluff {position}")

        # ─ 4. SB: 3-bet or fold (no flat-calling from SB) ─
        if position == "SB":
            # Already tried 3-bet above; if we didn't 3-bet, fold
            if bucket >= 6 and ActionType.CALL in valid:
                # Exception: very strong hands that didn't 3-bet this time → call
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fox: SB flat (b={bucket})")
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"fox: SB fold (b={bucket})")

        # ─ 5. BB defense (wide calling range) ─
        if position == "BB":
            bb_thresh = p["bb_defend_threshold"]
            # Defend even wider vs steal attempts
            steal_mult = exploit.get("steal_mult", 1.0)
            if steal_mult > 1.0:
                bb_thresh = max(1, bb_thresh - 1)
            if bucket >= bb_thresh:
                if ActionType.CALL in valid:
                    return BotAction(action=Action(type=ActionType.CALL),
                                     reasoning=f"fox: BB defend (b={bucket})")
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"fox: BB fold (b={bucket})")

        # ─ 6. Other positions: call with position-specific threshold ─
        call_thresh = _CALL_VS_OPEN.get(position, 5)
        if bucket >= call_thresh:
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fox: call vs open {position} (b={bucket})")

        # ─ 7. Fold ─
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"fox: check (b={bucket})")
        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"fox: fold vs open (b={bucket})")

    # ── Facing 3-bet: 4-bet, call, or fold ───────────────────────────

    def _preflop_vs_3bet(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object, bucket: int, _position: str,
    ) -> BotAction:
        hi = max(hole[0].rank, hole[1].rank)
        lo = min(hole[0].rank, hole[1].rank)
        suited = hole[0].suit == hole[1].suit

        # ─ 1. 4-bet value: AA, KK — always ─
        if hi == lo and hi >= 13:
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, 2.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning="fox: 4bet AA/KK")
            if ActionType.ALLIN in valid:
                return BotAction(
                    action=Action(type=ActionType.ALLIN,
                                  amount=player.current_bet + player.stack),
                    reasoning="fox: 4bet shove AA/KK")

        # ─ 2. 4-bet value: QQ ~70%, AKs ~65% ─
        is_qq = (hi == lo and hi == 12)
        is_aks = (hi == 14 and lo == 13 and suited)
        if is_qq or is_aks:
            freq = 0.70 if is_qq else 0.65
            if ActionType.RAISE in valid and random.random() < freq:
                amount = self._raise_amount(state, player, 2.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fox: 4bet {'QQ' if is_qq else 'AKs'}")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fox: call 3bet {'QQ' if is_qq else 'AKs'}")

        # ─ 3. 4-bet bluff: A5s/A4s (Ace blocker + wheel equity) ─
        if self._is_4bet_bluff_hand(hole):
            freq = self.params.get("4bet_bluff_freq", 0.08)
            if ActionType.RAISE in valid and random.random() < freq:
                amount = self._raise_amount(state, player, 2.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fox: 4bet bluff A{lo}s")

        # ─ 4. Call: JJ, TT, AKo, AQs, 99 (bucket >= continue_vs_3bet) ─
        continue_thresh = self.params["continue_vs_3bet"]
        if bucket >= continue_thresh:
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fox: call 3bet (b={bucket})")

        # ─ 5. Call with suited broadways and medium pairs (IP only) ─
        is_suited_broadway = (suited and hi >= 11 and lo >= 10)  # QJs, KTs, etc.
        is_medium_pair = (hi == lo and hi >= 8)  # 88, 99
        if (is_suited_broadway or is_medium_pair) and ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL),
                             reasoning=f"fox: call 3bet suited/pair (b={bucket})")

        # ─ 6. Fold everything else ─
        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"fox: fold vs 3bet (b={bucket})")

    # ── Facing 4-bet+: shove premium, fold rest ─────────────────────

    def _preflop_vs_4bet_plus(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object, bucket: int, _position: str,
    ) -> BotAction:
        hi = max(hole[0].rank, hole[1].rank)
        lo = min(hole[0].rank, hole[1].rank)
        suited = hole[0].suit == hole[1].suit

        # ─ 1. Shove AA, KK ─
        if hi == lo and hi >= 13:
            if ActionType.ALLIN in valid:
                return BotAction(
                    action=Action(type=ActionType.ALLIN,
                                  amount=player.current_bet + player.stack),
                    reasoning="fox: 5bet shove AA/KK")
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, 2.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning="fox: 5bet AA/KK")

        # ─ 2. QQ/AKs: shove if committed (SPR < 3), else call ─
        is_qq = (hi == lo and hi == 12)
        is_aks = (hi == 14 and lo == 13 and suited)
        if is_qq or is_aks:
            pot_total = sum(p.amount for p in state.pots) + sum(
                ps.current_bet for ps in state.seats)
            spr = player.stack / max(pot_total, 1)
            if spr < 3.0:
                if ActionType.ALLIN in valid:
                    return BotAction(
                        action=Action(type=ActionType.ALLIN,
                                      amount=player.current_bet + player.stack),
                        reasoning=f"fox: committed shove (SPR={spr:.1f})")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fox: call 4bet {'QQ' if is_qq else 'AKs'}")

        # ─ 3. AKo: call ~30% ─
        if hi == 14 and lo == 13 and not suited:
            if ActionType.CALL in valid and random.random() < 0.30:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning="fox: call 4bet AKo")

        # ─ 4. Fold everything else ─
        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"fox: fold vs 4bet+ (b={bucket})")

    # ══════════════════════════════════════════════════════════════════
    # POSTFLOP — with per-street decay, multiway awareness, 3bet-pot
    # ══════════════════════════════════════════════════════════════════

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        p = self.params
        ew = p["exploit_weight"]
        raw_ehs = self._compute_ehs(hole, state.community_cards)
        facing_bet = ActionType.CHECK not in valid

        # Hand classification
        hc = classify_hand_draws((hole[0], hole[1]), list(state.community_cards))
        blocker = (
            has_nut_blocker((hole[0], hole[1]), tuple(state.community_cards))
            if len(state.community_cards) >= 3 else False
        )

        ehs_add = _ehs_bonus(hc.made_hand)
        ehs = min(1.0, raw_ehs + ehs_add)
        board = self._get_board_texture(state.community_cards)

        # ── Stack / pot / SPR calculations ────────────────────────────
        pot_total = sum(pt.amount for pt in state.pots) + sum(
            ps.current_bet for ps in state.seats)
        stack = player.stack
        bb = max(state.big_blind, 1)
        stack_bb = stack / bb
        pot_bb = pot_total / bb
        spr = stack / max(pot_total, 1)

        # How much we need to call (if facing bet)
        call_amount = state.current_bet - player.current_bet if facing_bet else 0
        bet_to_stack = call_amount / max(stack, 1) if facing_bet else 0.0

        # ── Experimental: pre-compute shared values ─────────────────
        has_backdoor = (hc.has_backdoor_fd or hc.has_backdoor_sd) if p.get("use_backdoor_bluff") else False
        in_position = self._is_in_position(state) if p.get("use_ip_oop") else None

        # Barrel tracking (reset per hand)
        if p.get("use_barrel_plan"):
            if state.hand_number != self._last_barrel_hand:
                self._streets_bet = 0
                self._last_barrel_hand = state.hand_number

        # ── SPR-based pot commitment check ────────────────────────────
        # SPR < 1.5: already committed → shove decent hands or fold trash
        if spr < 1.5 and facing_bet:
            if ehs >= 0.35 or hc.made_hand in ("set", "two_pair", "overpair", "top_pair"):
                if ActionType.ALLIN in valid:
                    return BotAction(
                        action=Action(type=ActionType.ALLIN,
                                      amount=player.current_bet + stack),
                        reasoning=f"fox: committed shove SPR={spr:.1f} (ehs={ehs:.2f})")
                if ActionType.RAISE in valid:
                    amount = player.current_bet + stack
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"fox: committed push SPR={spr:.1f} (ehs={ehs:.2f})")
                if ActionType.CALL in valid:
                    return BotAction(action=Action(type=ActionType.CALL),
                                     reasoning=f"fox: committed call SPR={spr:.1f} (ehs={ehs:.2f})")
            else:
                if ActionType.CHECK in valid:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning=f"fox: committed check-fold SPR={spr:.1f} (ehs={ehs:.2f})")
                return BotAction(action=Action(type=ActionType.FOLD),
                                 reasoning=f"fox: committed fold SPR={spr:.1f} (ehs={ehs:.2f})")

        # ── Bet-to-stack ratio: facing >50% of stack, need premium ────
        if facing_bet and bet_to_stack > 0.50:
            # Calling >50% of stack: only with strong+ hand or pot-committed
            if ehs < 0.55 and hc.made_hand not in ("set", "two_pair", "overpair"):
                # Check if pot-committed (calling leaves <25% stack)
                remaining = stack - call_amount
                if remaining < stack * 0.25:
                    # Pot committed → shove with any decent hand or fold
                    if ehs >= 0.40:
                        if ActionType.ALLIN in valid:
                            return BotAction(
                                action=Action(type=ActionType.ALLIN,
                                              amount=player.current_bet + stack),
                                reasoning=f"fox: pot-committed shove (ehs={ehs:.2f})")
                        if ActionType.CALL in valid:
                            return BotAction(action=Action(type=ActionType.CALL),
                                             reasoning=f"fox: pot-committed call (ehs={ehs:.2f})")
                    return BotAction(action=Action(type=ActionType.FOLD),
                                     reasoning=f"fox: fold big bet (ehs={ehs:.2f}, b/s={bet_to_stack:.0%})")

        # ── EXP: Pot odds-based fold gate ───────────────────────────
        if p.get("use_pot_odds") and facing_bet and call_amount > 0:
            pot_odds = call_amount / (call_amount + pot_total)
            if ehs < pot_odds and not hc.has_strong_draw and hc.draw_count < 2:
                if hc.made_hand in ("mid_pair", "low_pair", "high_card"):
                    if ActionType.FOLD in valid:
                        return BotAction(action=Action(type=ActionType.FOLD),
                                         reasoning=f"fox: [exp] pot-odds fold (ehs={ehs:.2f} < odds={pot_odds:.2f})")

        # ── Exploit adjustments ──────────────────────────────────────
        exploit = self._get_opponent_exploit(state)
        base_bluff_mult = 1.0 + (exploit.get("bluff_mult", 1.0) - 1.0) * ew
        value_mult = exploit.get("value_mult", 1.0)
        respect_mult = exploit.get("respect_mult", 1.0)

        # Per-street bluff decay (turn/river bluffs are more expensive)
        street_decay = {
            Street.FLOP: 1.0,
            Street.TURN: p["turn_bluff_decay"],
            Street.RIVER: p["river_bluff_decay"],
        }
        bluff_mult = base_bluff_mult * street_decay.get(state.street, 1.0)

        # Multiway penalty (more opponents → harder to bluff)
        num_active_opps = sum(
            1 for ps in state.seats
            if ps.seat != self.seat and ps.is_active and not ps.is_eliminated
        )
        if num_active_opps > 1:
            mw_pen = max(0.3, 1.0 - p["multiway_bluff_penalty"] * (num_active_opps - 1))
            bluff_mult *= mw_pen

        # 3-bet pot detection → tighter, less bluffing
        preflop_raises = sum(
            1 for a in self._get_action_history()
            if a.get("street") == "preflop" and a["action_type"] in ("raise", "allin")
        )
        in_3bet_pot = preflop_raises >= 2
        if in_3bet_pot:
            bluff_mult *= 0.60

        # ── Big-pot caution: scale down bluffs as pot grows ───────────
        # Large pot (>30BB): reduce bluffs proportionally
        if pot_bb > 30:
            big_pot_dampener = max(0.30, 1.0 - (pot_bb - 30) / 120)
            bluff_mult *= big_pot_dampener

        # ── Deep-stack caution: reduce overbets when deep (>120BB) ────
        deep_stack = stack_bb > 120
        if deep_stack:
            bluff_mult *= 0.80  # less bluffing when deep

        # ── EXP: IP/OOP bluff adjustment ───────────────────────────
        if in_position is not None:
            bluff_mult *= 1.15 if in_position else 0.85

        # ── EXP: Barrel planning decay ─────────────────────────────
        if p.get("use_barrel_plan") and self._streets_bet > 0:
            barrel_decay = {1: 0.65, 2: 0.40}
            bluff_mult *= barrel_decay.get(self._streets_bet, 0.30)

        # Value sizing vs calling opponents
        effective_value_mult = p["value_bet_mult"]
        if value_mult > 1.2:
            effective_value_mult = min(p["overbet_mult"], effective_value_mult * value_mult * 0.85)

        # Deep-stack: cap overbet to 1.0x pot (protect stack)
        if deep_stack:
            effective_value_mult = min(effective_value_mult, 1.0)

        # Thresholds adjusted by respect_mult (Nit bet = real strength)
        if facing_bet and respect_mult > 1.0:
            eff_fold = min(0.60, p["fold_threshold"] * respect_mult * 1.5)
            eff_medium = min(0.70, p["medium_threshold"] * respect_mult)
            eff_strong = min(0.85, p["strong_threshold"] * respect_mult)
        else:
            eff_fold = p["fold_threshold"]
            eff_medium = p["medium_threshold"]
            eff_strong = p["strong_threshold"]

        # Big-pot facing bet: raise thresholds to avoid marginal calls in big pots
        if facing_bet and pot_bb > 40:
            big_pot_thresh_bump = min(0.08, (pot_bb - 40) / 500)
            eff_fold += big_pot_thresh_bump
            eff_medium += big_pot_thresh_bump
            eff_strong += big_pot_thresh_bump

        # ── Monster (EHS >= 0.80) ────────────────────────────────────
        if ehs >= p["monster_threshold"]:
            if ActionType.RAISE in valid:
                if not facing_bet and random.random() < p["check_raise_value_freq"] * 1.5:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning=f"fox: trap {hc.made_hand} (ehs={ehs:.2f})")
                # Deep-stack: only overbet with nuts-like hands (set+)
                if deep_stack:
                    if hc.made_hand in ("set",) and ehs >= 0.85:
                        mult = p["overbet_mult"]
                    else:
                        mult = effective_value_mult
                else:
                    mult = p["overbet_mult"] if random.random() < 0.4 else effective_value_mult
                amount = self._raise_amount(state, player, mult)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fox: monster {hc.made_hand} (ehs={ehs:.2f})")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fox: monster call (ehs={ehs:.2f})")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fox: monster slow-play (ehs={ehs:.2f})")

        # ── Strong (EHS >= 0.65) ─────────────────────────────────────
        if ehs >= (eff_strong if facing_bet else p["strong_threshold"]):
            if not facing_bet:
                # vs Station: always bet (they call but don't bet)
                if value_mult > 1.2 and ActionType.RAISE in valid:
                    amount = self._raise_amount(state, player, effective_value_mult)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"fox: value vs station (ehs={ehs:.2f})")
                if ActionType.CHECK in valid and random.random() < p["check_raise_value_freq"]:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning=f"fox: check-raise trap (ehs={ehs:.2f})")
                if ActionType.RAISE in valid:
                    # Deep-stack: smaller sizing with non-nut strong hands
                    size = effective_value_mult
                    if deep_stack and hc.made_hand not in ("set", "two_pair"):
                        size = min(size, 0.60)
                    amount = self._raise_amount(state, player, size)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"fox: value bet {hc.made_hand} (ehs={ehs:.2f})")
            else:
                # Facing bet: deep-stack + big pot = only raise with nut hands
                raise_freq = 0.35
                if deep_stack and pot_bb > 30:
                    if hc.made_hand not in ("set", "two_pair"):
                        raise_freq = 0.10  # pot control with overpair/TPGK when deep
                if ActionType.RAISE in valid and random.random() < raise_freq:
                    amount = self._raise_amount(state, player, 0.8)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"fox: raise strong (ehs={ehs:.2f})")
                if ActionType.CALL in valid:
                    return BotAction(action=Action(type=ActionType.CALL),
                                     reasoning=f"fox: call strong (ehs={ehs:.2f})")

        # ── Medium (EHS >= 0.40): c-bet or pot control ───────────────
        if ehs >= (eff_medium if facing_bet else p["medium_threshold"]):
            if not facing_bet:
                if self._was_preflop_raiser and ActionType.RAISE in valid:
                    cbet_freq = self._texture_cbet_freq(board)
                    cbet_freq *= bluff_mult
                    if random.random() < cbet_freq:
                        cbet_size = self._texture_cbet_size(board)
                        amount = self._raise_amount(state, player, cbet_size)
                        return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                         reasoning=f"fox: cbet {board['texture']} (ehs={ehs:.2f})")

                if hc.draw_count >= 2 and ActionType.RAISE in valid:
                    if random.random() < p["combo_draw_raise_freq"]:
                        amount = self._raise_amount(state, player, 0.75)
                        return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                         reasoning=f"fox: combo draw (draws={hc.draw_count})")

                if hc.has_strong_draw and ActionType.RAISE in valid:
                    if random.random() < p["semi_bluff_freq"] * bluff_mult:
                        amount = self._raise_amount(state, player, 0.65)
                        return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                         reasoning=f"fox: semi-bluff (ehs={ehs:.2f})")

                if ActionType.CHECK in valid and random.random() < p["check_raise_bluff_freq"]:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning="fox: check (bluff setup)")
                if ActionType.CHECK in valid:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning=f"fox: pot control {hc.made_hand} (ehs={ehs:.2f})")
            else:
                # EXP: Medium fold vs big bets
                if p.get("use_medium_fold_big"):
                    btp = call_amount / max(pot_total, 1)
                    if btp > 0.75 and ehs < 0.52 and not hc.has_strong_draw and hc.draw_count < 2:
                        if hc.made_hand in ("mid_pair", "low_pair", "high_card"):
                            if ActionType.FOLD in valid:
                                return BotAction(action=Action(type=ActionType.FOLD),
                                                 reasoning=f"fox: [exp] fold medium vs big bet (ehs={ehs:.2f})")
                if hc.draw_count >= 2 and ActionType.RAISE in valid and random.random() < 0.45:
                    amount = self._raise_amount(state, player, 0.75)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"fox: combo draw raise vs bet")
                if hc.has_strong_draw and ActionType.RAISE in valid and random.random() < 0.30:
                    amount = self._raise_amount(state, player, 0.75)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"fox: draw raise (ehs={ehs:.2f})")
                if ActionType.CALL in valid:
                    return BotAction(action=Action(type=ActionType.CALL),
                                     reasoning=f"fox: call medium (ehs={ehs:.2f})")

        # ── Weak with draw (EHS >= fold_threshold) ───────────────────
        if ehs >= eff_fold:
            if not facing_bet:
                if hc.has_any_draw and ActionType.RAISE in valid:
                    sb_freq = p["semi_bluff_freq"] * 0.5 * bluff_mult
                    if has_backdoor:
                        sb_freq *= 1.30  # EXP: backdoor bonus
                    if random.random() < sb_freq:
                        amount = self._raise_amount(state, player, 0.55)
                        return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                         reasoning=f"fox: draw semi-bluff (ehs={ehs:.2f})")
                if self._was_preflop_raiser and ActionType.RAISE in valid:
                    cbet_bluff = p["cbet_bluff_freq"] * bluff_mult
                    if has_backdoor:
                        cbet_bluff *= 1.30  # EXP: backdoor bonus
                    if random.random() < cbet_bluff:
                        cbet_size = self._texture_cbet_size(board)
                        amount = self._raise_amount(state, player, cbet_size)
                        return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                         reasoning=f"fox: cbet bluff (ehs={ehs:.2f})")
                if ActionType.CHECK in valid:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning=f"fox: weak check (ehs={ehs:.2f})")
            else:
                if hc.has_any_draw and ActionType.CALL in valid:
                    return BotAction(action=Action(type=ActionType.CALL),
                                     reasoning=f"fox: draw call (ehs={ehs:.2f})")
                if hc.has_overcards and ActionType.CALL in valid:
                    if random.random() < p["overcards_continue_freq"]:
                        return BotAction(action=Action(type=ActionType.CALL),
                                         reasoning=f"fox: overcards call (ehs={ehs:.2f})")

        # ── EXP: River thin value bet ──────────────────────────────
        if p.get("use_river_thin_value") and not facing_bet:
            if state.street == Street.RIVER and ehs >= 0.50:
                if hc.made_hand in ("top_pair", "overpair", "two_pair"):
                    thin_freq = 0.45
                    if value_mult > 1.2:
                        thin_freq = 1.0  # always vs stations
                    if random.random() < thin_freq and ActionType.RAISE in valid:
                        amount = self._raise_amount(state, player, 0.33)
                        return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                         reasoning=f"fox: [exp] river thin value (ehs={ehs:.2f})")

        # ── Air: bluff or fold ───────────────────────────────────────
        if not facing_bet:
            if bluff_mult > 1.3 and ActionType.RAISE in valid:
                probe_freq = 0.35 * min(bluff_mult, 2.5) / 2.0
                # EXP: Backdoor bluff bonus
                if has_backdoor or blocker:
                    probe_freq *= 1.40
                if random.random() < probe_freq:
                    amount = self._raise_amount(state, player, 0.40)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"fox: probe bluff (ehs={ehs:.2f})")
            if state.street == Street.RIVER and blocker and ActionType.RAISE in valid:
                river_bluff = p["river_bluff_freq"] * bluff_mult
                if random.random() < river_bluff:
                    amount = self._raise_amount(state, player, p["river_bluff_mult"])
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"fox: river blocker bluff (ehs={ehs:.2f})")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fox: air check (ehs={ehs:.2f})")

        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"fox: air fold (ehs={ehs:.2f})")

    # ── Helpers ──────────────────────────────────────────────────────

    def _raise_amount(self, state: GameState, player: object, multiplier: float) -> int:
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        effective_pot = pot_total + street_bets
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
        return "Fox (Pro)"

    def _description(self) -> str:
        return "Balanced, exploitative, position-aware strategy."
