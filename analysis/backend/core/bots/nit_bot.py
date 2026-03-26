"""Nit Bot — "Turtle": Ultra-tight, never bluffs.

Top ~10% preflop range (bucket >= 6).
Only raises with premium. Folds to aggression without strong hands.
Never bluffs, no c-bets with air. Very straightforward.
"""

from __future__ import annotations

import random

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.bots.hand_strength import (
    get_preflop_bucket,
    monte_carlo_hand_strength,
)
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState, Street

_PREFLOP_PLAY_THRESHOLD = 6  # Top ~10%

_STRONG_HAND = 0.80   # Raise threshold
_CONTINUE = 0.55      # Call/continue threshold
_FOLD_VS_RAISE = 0.70 # Fold to raise if below this


class NitBot(BaseBot):
    """Turtle: Ultra-tight, only plays premium, never bluffs."""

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
                                 reasoning=f"turtle: weak (bucket={bucket}), free check")
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"turtle: weak (bucket={bucket}), folding")

        # Premium (bucket 7): raise
        if bucket >= 7:
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=3.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"turtle: premium (bucket={bucket}), raising")

        # Bucket 6: call (rarely raise)
        if ActionType.RAISE in valid and random.random() < 0.15:
            amount = self._raise_amount(state, player, multiplier=2.5)
            return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                             reasoning=f"turtle: strong (bucket={bucket}), raising")

        if ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL),
                             reasoning=f"turtle: strong (bucket={bucket}), calling")
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"turtle: strong (bucket={bucket}), checking")

        return self._default_action(valid, f"turtle: bucket={bucket} fallback")

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), state.community_cards, num_simulations=50,
        )
        facing_bet = ActionType.CHECK not in valid

        # Safety: never fold very strong hands (flush/straight/etc.)
        if ehs >= 0.75:
            if ActionType.RAISE in valid and random.random() < 0.5:
                amount = self._raise_amount(state, player, multiplier=0.7)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"turtle: strong hand (ehs={ehs:.2f}), value raise")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"turtle: strong hand (ehs={ehs:.2f}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"turtle: strong hand (ehs={ehs:.2f}), checking")

        # Strong hand: raise for value
        if ehs >= _STRONG_HAND:
            if ActionType.RAISE in valid and random.random() < 0.6:
                amount = self._raise_amount(state, player, multiplier=0.7)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"turtle: strong (ehs={ehs:.2f}), value raise")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"turtle: strong (ehs={ehs:.2f}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"turtle: strong (ehs={ehs:.2f}), checking")

        # Decent hand: only continue if above threshold
        if ehs >= _CONTINUE:
            if facing_bet:
                # Fold to re-raise if not very strong
                if ehs < _FOLD_VS_RAISE and state.current_bet > sum(p.amount for p in state.pots) * 0.5:
                    return BotAction(action=Action(type=ActionType.FOLD),
                                     reasoning=f"turtle: scared (ehs={ehs:.2f}), folding vs big bet")
                if ActionType.CALL in valid:
                    return BotAction(action=Action(type=ActionType.CALL),
                                     reasoning=f"turtle: decent (ehs={ehs:.2f}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"turtle: decent (ehs={ehs:.2f}), checking")

        # Weak hand: always fold to bets, check if free
        if not facing_bet and ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"turtle: weak (ehs={ehs:.2f}), free check")
        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"turtle: weak (ehs={ehs:.2f}), folding")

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
        return "Turtle (Nit)"

    def _description(self) -> str:
        return "Ultra-tight, only plays premium hands, never bluffs."
