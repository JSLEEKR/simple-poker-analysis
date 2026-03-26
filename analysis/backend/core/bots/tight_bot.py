"""Tight Bot (Lv2) -- Rule-based tight-passive strategy.

Plays only the top ~20% of hands preflop.
Postflop: fit-or-fold based on Monte Carlo hand strength.
Rarely bluffs, mostly calls when hand is decent.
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


# Preflop: play buckets 4-7 (~top 20-25% of hands)
_PREFLOP_PLAY_THRESHOLD = 4

# Postflop thresholds
_STRONG_HAND = 0.7       # Value bet / raise
_DECENT_HAND = 0.4       # Call
# Below _DECENT_HAND -> fold (if facing a bet)


class TightBot(BaseBot):
    """Lv2: Tight-passive strategy.

    - Preflop: top ~20% hands only.
    - Postflop: fit-or-fold with MC hand strength.
    - Rarely bluffs, mostly check/call.
    """

    def decide_action(self, state: GameState) -> BotAction:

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

        if state.street == Street.PREFLOP:
            return self._preflop_decision(state, valid, hole, player)
        else:
            return self._postflop_decision(state, valid, hole, player)

    def _preflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        bucket = get_preflop_bucket(hole[0], hole[1])

        if bucket < _PREFLOP_PLAY_THRESHOLD:
            # Weak hand: fold if facing a bet, check if free
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"tight: weak hand (bucket={bucket}), free check",
                )
            return BotAction(
                action=Action(type=ActionType.FOLD),
                reasoning=f"tight: weak hand (bucket={bucket}), folding",
            )

        # Playable hand
        if bucket >= 7:
            # Premium: raise
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=3.0)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"tight: premium (bucket={bucket}), raising",
                )

        if bucket >= 5:
            # Strong: call or small raise
            if ActionType.RAISE in valid and random.random() < 0.2:
                amount = self._raise_amount(state, player, multiplier=2.5)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"tight: strong (bucket={bucket}), raising",
                )

        # Playable: call
        if ActionType.CALL in valid:
            return BotAction(
                action=Action(type=ActionType.CALL),
                reasoning=f"tight: playable (bucket={bucket}), calling",
            )
        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"tight: playable (bucket={bucket}), checking",
            )

        return self._default_action(valid, f"tight: bucket={bucket} fallback")

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), state.community_cards, num_simulations=50,
        )

        facing_bet = ActionType.CHECK not in valid

        if ehs >= _STRONG_HAND:
            # Strong hand: value bet / raise
            if ActionType.RAISE in valid and random.random() < 0.5:
                amount = self._raise_amount(state, player, multiplier=0.7)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"tight: strong postflop (ehs={ehs:.2f}), raising",
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"tight: strong postflop (ehs={ehs:.2f}), calling",
                )
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"tight: strong postflop (ehs={ehs:.2f}), checking",
                )

        if ehs >= _DECENT_HAND:
            # Decent: check or call
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"tight: decent postflop (ehs={ehs:.2f}), checking",
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"tight: decent postflop (ehs={ehs:.2f}), calling",
                )

        # Weak hand
        if not facing_bet and ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"tight: weak postflop (ehs={ehs:.2f}), free check",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"tight: weak postflop (ehs={ehs:.2f}), folding",
        )

    def _raise_amount(self, state: GameState, player: object, multiplier: float) -> int:
        """Calculate raise amount as a multiplier of the pot."""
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
        return BotAction(
            action=Action(type=valid[0], amount=0), reasoning=reasoning,
        )

    def _display_name(self) -> str:
        return "Tight Bot (Lv2)"

    def _description(self) -> str:
        return "Top 20% hand range, passive play."
