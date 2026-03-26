"""Passive Bot — "Rock": Ultra-passive, showdown-bound strategy.

Plays ALL hands preflop (no range restriction).
Preflop: Only raises with AA/KK. Otherwise limps/calls everything. No 3-betting.
Postflop: Only raises with nuts/second-nuts (percentile >= 0.95).
          Check/call with decent hands, fold weak hands facing bets.
          Never bluffs.
"""

from __future__ import annotations

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.bots.hand_strength import (
    board_hand_percentile,
    get_preflop_bucket,
    monte_carlo_hand_strength,
)
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState, Street

# Postflop thresholds
_NUTS_PERCENTILE = 0.95    # Only raise with near-nuts
_DECENT_HAND = 0.35        # Check/call threshold
# Below _DECENT_HAND facing a bet -> fold


class PassiveBot(BaseBot):
    """Rock: Ultra-passive, never bluffs, only raises the nuts."""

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

        # Only raise with AA or KK (bucket 7, ranks 14/13 pairs)
        r1, r2 = hole[0].rank, hole[1].rank
        is_aa_kk = r1 == r2 and r1 >= 13

        if is_aa_kk and ActionType.RAISE in valid:
            amount = self._raise_amount(state, player, multiplier=3.0)
            return BotAction(
                action=Action(type=ActionType.RAISE, amount=amount),
                reasoning=f"rock: premium pair (bucket={bucket}), raising",
            )

        # Everything else: just call or check
        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"rock: passive preflop (bucket={bucket}), checking",
            )
        if ActionType.CALL in valid:
            return BotAction(
                action=Action(type=ActionType.CALL),
                reasoning=f"rock: passive preflop (bucket={bucket}), calling",
            )

        return self._default_action(valid, f"rock: bucket={bucket} fallback")

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), state.community_cards, num_simulations=50,
        )

        facing_bet = ActionType.CHECK not in valid

        # Check if we have the nuts/second-nuts
        if len(state.community_cards) >= 3:
            percentile = board_hand_percentile(
                (hole[0], hole[1]), tuple(state.community_cards),
            )
            if percentile >= _NUTS_PERCENTILE and ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=0.75)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"rock: near-nuts (pctl={percentile:.2f}), raising",
                )

        # Safety: never fold very strong hands (flush/straight/etc.)
        if ehs >= 0.75:
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"rock: strong hand (ehs={ehs:.2f}), checking (passive)",
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"rock: strong hand (ehs={ehs:.2f}), calling",
                )

        # Decent hand: check or call
        if ehs >= _DECENT_HAND:
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"rock: decent (ehs={ehs:.2f}), checking",
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"rock: decent (ehs={ehs:.2f}), calling",
                )

        # Weak hand
        if not facing_bet and ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"rock: weak (ehs={ehs:.2f}), free check",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"rock: weak (ehs={ehs:.2f}), folding",
        )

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
        return "Rock (Passive)"

    def _description(self) -> str:
        return "Ultra-passive: calls everything, only raises the nuts."
