"""Random Bot (Lv1) -- Fully implemented.

Selects a random valid action each turn. For raise actions, picks a
random amount between min_raise and pot size, capped by player stack.
"""

from __future__ import annotations

import random as rand_module

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState


class RandomBot(BaseBot):
    """Lv1: Selects a random valid action each turn."""

    def decide_action(self, state: GameState) -> BotAction:
        """Pick a random valid action. If raising, pick a random legal amount."""

        valid = self.get_valid_actions(state)
        if not valid:
            return BotAction(
                action=Action(type=ActionType.FOLD, amount=0),
                reasoning="no valid actions available, defaulting to fold",
            )

        chosen = rand_module.choice(valid)

        amount = 0
        if chosen == ActionType.RAISE:
            player = next(
                (ps for ps in state.seats if ps.seat == self.seat), None
            )
            if not player:
                return BotAction(
                    action=Action(type=ActionType.FOLD, amount=0),
                    reasoning="player seat not found, defaulting to fold",
                )

            min_raise_to = state.current_bet + state.min_raise
            pot_total = sum(p.amount for p in state.pots)
            street_bets = sum(ps.current_bet for ps in state.seats)
            effective_pot = pot_total + street_bets

            max_raise = player.current_bet + player.stack
            upper_bound = max(min_raise_to, effective_pot)
            upper_bound = min(upper_bound, max_raise)

            if upper_bound < min_raise_to:
                upper_bound = min_raise_to

            amount = rand_module.randint(min_raise_to, upper_bound)

            if player and amount > player.current_bet + player.stack:
                amount = player.current_bet + player.stack

        elif chosen == ActionType.ALLIN:
            player = next(
                (ps for ps in state.seats if ps.seat == self.seat), None
            )
            amount = (player.current_bet + player.stack) if player else 0

        return BotAction(
            action=Action(type=chosen, amount=amount),
            reasoning="random choice",
        )

    def _display_name(self) -> str:
        return "Random Bot (Lv1)"

    def _description(self) -> str:
        return "Completely random actions. For beginners."
