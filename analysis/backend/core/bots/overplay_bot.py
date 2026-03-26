"""Overplay Bot — "Whale": Overvalues top pair, triple barrels.

Top 20% preflop range (bucket >= 4).
Postflop: Never folds top pair+. Calls all check-raises with top pair.
          Triple barrels as preflop raiser. Aggressive with two pair+.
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

_PREFLOP_PLAY_THRESHOLD = 4  # Top ~20%

# Made hand categories that count as "strong enough to never fold"
_NEVER_FOLD = {"set", "two_pair", "overpair", "top_pair"}
_AGGRO_HANDS = {"set", "two_pair", "overpair"}


class OverplayBot(BaseBot):
    """Whale: Overvalues top pair, triple barrels, never folds strong made hands."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._was_preflop_raiser = False

    def decide_action(self, state: GameState) -> BotAction:
        valid = self.get_valid_actions(state)
        if not valid:
            return BotAction(action=Action(type=ActionType.FOLD, amount=0), reasoning="no valid actions")

        player = state.seats[self.seat - 1]
        hole = player.hole_cards
        if not hole or len(hole) < 2:
            return self._default_action(valid, "no hole cards")

        if state.street == Street.PREFLOP:
            result = self._preflop_decision(state, valid, hole, player)
            if result.action.type in (ActionType.RAISE, ActionType.ALLIN):
                self._was_preflop_raiser = True
            return result
        return self._postflop_decision(state, valid, hole, player)

    def _preflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        bucket = get_preflop_bucket(hole[0], hole[1])

        if bucket < _PREFLOP_PLAY_THRESHOLD:
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"whale: weak (bucket={bucket}), checking")
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"whale: weak (bucket={bucket}), folding")

        # Premium: raise big
        if bucket >= 7:
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=3.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"whale: premium (bucket={bucket}), raising big")

        # Strong: raise
        if bucket >= 5:
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=2.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"whale: strong (bucket={bucket}), raising")

        # Playable: call
        if ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL),
                             reasoning=f"whale: playable (bucket={bucket}), calling")
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"whale: playable (bucket={bucket}), checking")

        return self._default_action(valid, f"whale: bucket={bucket} fallback")

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        facing_bet = ActionType.CHECK not in valid

        # EHS check first — catches flush/straight that classify misses
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), state.community_cards, num_simulations=50,
        )

        # Very strong hand (flush, straight, etc.): raise aggressively
        if ehs >= 0.80:
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=1.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"whale: monster (ehs={ehs:.2f}), raising pot")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"whale: monster (ehs={ehs:.2f}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"whale: monster (ehs={ehs:.2f}), trapping")

        # Classify our made hand
        hc = classify_hand_draws((hole[0], hole[1]), list(state.community_cards))
        made = hc.made_hand

        # --- Two pair+ / Set: raise aggressively ---
        if made in _AGGRO_HANDS:
            if made == "set" and ActionType.ALLIN in valid and random.random() < 0.4:
                allin_amount = player.current_bet + player.stack
                return BotAction(action=Action(type=ActionType.ALLIN, amount=allin_amount),
                                 reasoning=f"whale: {made}, going all-in!")
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=1.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"whale: {made}, raising pot")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"whale: {made}, calling")
            if ActionType.CHECK in valid:
                # Check-raise: check then raise next opportunity
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"whale: {made}, check (trapping)")

        # --- Top pair: NEVER fold, call everything ---
        if made == "top_pair":
            # Triple barrel if we were preflop raiser
            if not facing_bet and self._was_preflop_raiser and ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=0.7)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"whale: top pair, barrel bet")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"whale: top pair, calling (never fold)")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"whale: top pair, checking")
            # Even facing a raise with top pair: call
            return self._default_action(valid, "whale: top pair, never fold")

        # --- Medium hands: triple barrel if preflop raiser, otherwise fit-or-fold ---
        if not facing_bet and self._was_preflop_raiser and ActionType.RAISE in valid:
            # Triple barrel even with medium hands
            if ehs >= 0.30 or random.random() < 0.3:
                amount = self._raise_amount(state, player, multiplier=0.6)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"whale: barrel (ehs={ehs:.2f})")

        if ehs >= 0.40:
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"whale: medium (ehs={ehs:.2f}), checking")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"whale: medium (ehs={ehs:.2f}), calling")

        # Weak hand
        if not facing_bet and ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"whale: weak (ehs={ehs:.2f}), free check")
        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"whale: weak (ehs={ehs:.2f}), folding")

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
        return "Whale (Overplay)"

    def _description(self) -> str:
        return "Overvalues top pair, triple barrels, never folds strong hands."
