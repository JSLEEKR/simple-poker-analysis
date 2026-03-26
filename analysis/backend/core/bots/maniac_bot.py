"""Maniac Bot — "Bomb": Ultra-aggressive, raises everything.

~60% preflop range (bucket >= 1).
Raises almost always. 3-bets ~30%. Frequent all-ins.
Postflop: Maximum aggression. Overbets, check-raises, bluff-shoves.
Only folds facing all-in with very weak hands.
"""

from __future__ import annotations

import random

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.bots.hand_strength import (
    get_preflop_bucket,
    has_nut_blocker,
    monte_carlo_hand_strength,
)
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState, Street

_PREFLOP_PLAY_THRESHOLD = 1  # ~60% range

_THREE_BET_FREQ = 0.30
_OVERBET_FREQ = 0.40
_CHECK_RAISE_FREQ = 0.35
_ALLIN_STRONG = 0.30
_BLUFF_SHOVE_FREQ = 0.12


class ManiacBot(BaseBot):
    """Bomb: Maximum aggression, overbets and shoves constantly."""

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
                                 reasoning=f"bomb: trash (bucket={bucket}), checking")
            # Even trash: sometimes raise as a bluff
            if ActionType.RAISE in valid and random.random() < 0.15:
                amount = self._raise_amount(state, player, multiplier=2.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"bomb: trash bluff (bucket={bucket})")
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"bomb: trash (bucket={bucket}), folding")

        facing_bet = ActionType.CHECK not in valid

        # Premium: all-in or big raise
        if bucket >= 7:
            if ActionType.ALLIN in valid and random.random() < 0.35:
                allin_amount = player.current_bet + player.stack
                return BotAction(action=Action(type=ActionType.ALLIN, amount=allin_amount),
                                 reasoning=f"bomb: premium (bucket={bucket}), ALL-IN!")
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=4.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"bomb: premium (bucket={bucket}), big raise")

        # Strong: raise always, 3-bet
        if bucket >= 5:
            if facing_bet and ActionType.RAISE in valid and random.random() < _THREE_BET_FREQ:
                amount = self._raise_amount(state, player, multiplier=3.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"bomb: 3-bet (bucket={bucket})")
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=3.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"bomb: strong (bucket={bucket}), raising")

        # Medium/weak playable: raise most of the time
        if ActionType.RAISE in valid and random.random() < 0.70:
            amount = self._raise_amount(state, player, multiplier=2.5)
            return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                             reasoning=f"bomb: aggro raise (bucket={bucket})")
        if facing_bet and ActionType.RAISE in valid and random.random() < _THREE_BET_FREQ:
            amount = self._raise_amount(state, player, multiplier=3.0)
            return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                             reasoning=f"bomb: 3-bet light (bucket={bucket})")

        if ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL),
                             reasoning=f"bomb: playable (bucket={bucket}), calling")
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"bomb: playable (bucket={bucket}), checking")

        return self._default_action(valid, f"bomb: bucket={bucket} fallback")

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), state.community_cards, num_simulations=50,
        )
        facing_bet = ActionType.CHECK not in valid

        blocker = (
            has_nut_blocker((hole[0], hole[1]), tuple(state.community_cards))
            if len(state.community_cards) >= 3
            else False
        )

        # --- Very strong hand safety: never fold flush/straight/etc. ---
        if ehs >= 0.75:
            if ActionType.ALLIN in valid and random.random() < 0.45:
                allin_amount = player.current_bet + player.stack
                return BotAction(action=Action(type=ActionType.ALLIN, amount=allin_amount),
                                 reasoning=f"bomb: monster (ehs={ehs:.2f}), ALL-IN!")
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=2.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"bomb: monster (ehs={ehs:.2f}), overbet 2x")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"bomb: monster (ehs={ehs:.2f}), calling")

        # --- Strong hand: overbet or all-in ---
        if ehs >= 0.65:
            if ActionType.ALLIN in valid and random.random() < _ALLIN_STRONG:
                allin_amount = player.current_bet + player.stack
                return BotAction(action=Action(type=ActionType.ALLIN, amount=allin_amount),
                                 reasoning=f"bomb: strong (ehs={ehs:.2f}), ALL-IN!")
            if ActionType.RAISE in valid:
                mult = random.choice([1.5, 2.0, 2.0])  # Overbets
                amount = self._raise_amount(state, player, multiplier=mult)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"bomb: strong (ehs={ehs:.2f}), overbet {mult}x")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"bomb: strong (ehs={ehs:.2f}), calling")

        # --- Medium hand: bet/raise aggressively ---
        if ehs >= 0.35:
            if not facing_bet:
                # Check-raise trap
                if ActionType.CHECK in valid and random.random() < _CHECK_RAISE_FREQ:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning=f"bomb: check-raise setup (ehs={ehs:.2f})")
                if ActionType.RAISE in valid:
                    mult = random.choice([0.8, 1.0, 1.5])
                    amount = self._raise_amount(state, player, multiplier=mult)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"bomb: medium aggro (ehs={ehs:.2f}), {mult}x pot")
            else:
                # Facing bet: raise back
                if ActionType.RAISE in valid and random.random() < 0.50:
                    amount = self._raise_amount(state, player, multiplier=1.0)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"bomb: raise back (ehs={ehs:.2f})")
                if ActionType.CALL in valid:
                    return BotAction(action=Action(type=ActionType.CALL),
                                     reasoning=f"bomb: medium (ehs={ehs:.2f}), calling")

        # --- Weak hand: bluff heavily ---
        if not facing_bet:
            if ActionType.RAISE in valid and random.random() < 0.55:
                mult = random.choice([0.7, 1.0, 1.5])
                amount = self._raise_amount(state, player, multiplier=mult)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"bomb: bluff (ehs={ehs:.2f}), {mult}x pot")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"bomb: weak (ehs={ehs:.2f}), checking")

        # Facing bet: bluff-shove or call light
        if blocker and ActionType.ALLIN in valid and random.random() < _BLUFF_SHOVE_FREQ:
            allin_amount = player.current_bet + player.stack
            return BotAction(action=Action(type=ActionType.ALLIN, amount=allin_amount),
                             reasoning=f"bomb: blocker shove (ehs={ehs:.2f})")
        if ActionType.RAISE in valid and random.random() < 0.25:
            amount = self._raise_amount(state, player, multiplier=1.5)
            return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                             reasoning=f"bomb: bluff raise (ehs={ehs:.2f})")

        # Only fold with very weak hand facing big bet
        if ehs < 0.20:
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"bomb: very weak (ehs={ehs:.2f}), finally folding")

        if ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL),
                             reasoning=f"bomb: weak (ehs={ehs:.2f}), calling light")
        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"bomb: weak (ehs={ehs:.2f}), folding")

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
        return "Bomb (Maniac)"

    def _description(self) -> str:
        return "Maximum aggression: overbets, shoves, and bluffs constantly."
