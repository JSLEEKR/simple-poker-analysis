"""Calling Station Bot — "Fish": Calls everything, never bluffs.

~30% preflop range (bucket >= 3).
Preflop: Mostly calls, rarely raises.
Postflop: Calls with any pair or any draw. Never folds with showdown value.
          Rarely raises (only two pair+). Never bluffs. No initiative.
"""

from __future__ import annotations

import random

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.bots.draw_detection import classify_hand_draws
from backend.core.bots.hand_strength import (
    get_preflop_bucket,
    monte_carlo_hand_strength,
)
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState, Street

_PREFLOP_PLAY_THRESHOLD = 3  # ~30% range

# Made hands where we never fold
_HAS_SHOWDOWN = {"set", "two_pair", "overpair", "top_pair", "mid_pair", "low_pair"}
# Only raise with these
_RAISE_HANDS = {"set", "two_pair", "overpair"}


class StationBot(BaseBot):
    """Fish: Calls everything with any piece of the board, never bluffs."""

    def decide_action(self, state: GameState) -> BotAction:
        valid = self.get_valid_actions(state)
        if not valid:
            return BotAction(action=Action(type=ActionType.FOLD, amount=0), reasoning="no valid actions")

        player = state.seats[self.seat - 1]
        hole = player.hole_cards
        if not hole or len(hole) < 2:
            return self._default_action(valid, "no hole cards")

        if state.street == Street.PREFLOP:
            return self._preflop_decision(state, valid, hole, player)
        return self._postflop_decision(state, valid, hole, player)

    def _preflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        bucket = get_preflop_bucket(hole[0], hole[1])

        if bucket < _PREFLOP_PLAY_THRESHOLD:
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fish: weak (bucket={bucket}), free check")
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"fish: weak (bucket={bucket}), folding")

        # Premium: raise (rarely)
        if bucket >= 7 and ActionType.RAISE in valid:
            amount = self._raise_amount(state, player, multiplier=2.5)
            return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                             reasoning=f"fish: premium (bucket={bucket}), raising")

        # Everything else: just call
        if ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL),
                             reasoning=f"fish: playable (bucket={bucket}), calling")
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"fish: playable (bucket={bucket}), checking")

        return self._default_action(valid, f"fish: bucket={bucket} fallback")

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        facing_bet = ActionType.CHECK not in valid

        # EHS check first — catches flush/straight that classify_hand_draws misses
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), state.community_cards, num_simulations=50,
        )

        # Very strong hand (flush, straight, etc.): never fold, raise sometimes
        if ehs >= 0.75:
            if ActionType.RAISE in valid and random.random() < 0.35:
                amount = self._raise_amount(state, player, multiplier=0.7)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fish: strong hand (ehs={ehs:.2f}), raising")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fish: strong hand (ehs={ehs:.2f}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fish: strong hand (ehs={ehs:.2f}), checking")

        # Classify hand
        hc = classify_hand_draws((hole[0], hole[1]), list(state.community_cards))
        made = hc.made_hand

        # --- Any pair: call everything, never fold ---
        if made in _HAS_SHOWDOWN:
            # Raise only with very strong hands (and rarely)
            if made in _RAISE_HANDS and ActionType.RAISE in valid and random.random() < 0.30:
                amount = self._raise_amount(state, player, multiplier=0.7)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"fish: {made}, raising (rare)")

            # Otherwise: call or check (never fold with any pair)
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fish: {made}, calling (never fold)")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fish: {made}, checking")

            return self._default_action(valid, f"fish: {made}, never fold")

        # --- Has draw: call ---
        if hc.has_any_draw:
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fish: draw ({made}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fish: draw ({made}), checking")

        # --- High card with overcards: call small bets ---
        if hc.has_overcards:
            if not facing_bet and ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fish: overcards, checking")
            ehs = monte_carlo_hand_strength(
                (hole[0], hole[1]), state.community_cards, num_simulations=50,
            )
            if ehs >= 0.30 and ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fish: overcards (ehs={ehs:.2f}), calling")

        # --- Pure high card, no draws: EHS safety net then fold ---
        # Catch any remaining strong hands (flush/straight missed by classify)
        if ehs >= 0.50:
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"fish: decent (ehs={ehs:.2f}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"fish: decent (ehs={ehs:.2f}), checking")
        if not facing_bet and ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"fish: high card, free check")
        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"fish: high card (ehs={ehs:.2f}), no draw, folding")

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
        if ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL), reasoning=reasoning)
        if ActionType.FOLD in valid:
            return BotAction(action=Action(type=ActionType.FOLD), reasoning=reasoning)
        return BotAction(action=Action(type=valid[0], amount=0), reasoning=reasoning)

    def _display_name(self) -> str:
        return "Fish (Station)"

    def _description(self) -> str:
        return "Calling station: calls with any pair or draw, never bluffs."
