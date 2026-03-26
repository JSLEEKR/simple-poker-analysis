"""LAG Bluffer Bot — "Shark": Loose-aggressive with heavy bluffing.

~35% preflop range (bucket >= 2).
Frequent raises, 3-bet bluffs, steal attempts.
Postflop: C-bets 75%, semi-bluffs draws, pure bluffs with nut blockers,
          overbets strong hands, check-raise bluffs.
"""

from __future__ import annotations

import random

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.bots.draw_detection import classify_hand_draws
from backend.core.bots.hand_strength import (
    get_preflop_bucket,
    has_nut_blocker,
    monte_carlo_hand_strength,
)
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState, Street

_PREFLOP_PLAY_THRESHOLD = 2  # ~35% range

_CBET_FREQ = 0.75
_SEMI_BLUFF_FREQ = 0.55
_PURE_BLUFF_FREQ = 0.25
_CHECK_RAISE_BLUFF = 0.15
_THREE_BET_BLUFF = 0.15


class LAGBot(BaseBot):
    """Shark: Loose-aggressive bluffer with nut-blocker bluffs."""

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
                                 reasoning=f"shark: trash (bucket={bucket}), checking")
            # Steal attempt with marginal hands
            if bucket >= 1 and ActionType.RAISE in valid and random.random() < 0.12:
                amount = self._raise_amount(state, player, multiplier=2.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: steal attempt (bucket={bucket})")
            return BotAction(action=Action(type=ActionType.FOLD),
                             reasoning=f"shark: trash (bucket={bucket}), folding")

        facing_bet = ActionType.CHECK not in valid

        # Premium: raise big or 3-bet
        if bucket >= 7:
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=3.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: premium (bucket={bucket}), raising big")
            if ActionType.ALLIN in valid and random.random() < 0.2:
                allin_amount = player.current_bet + player.stack
                return BotAction(action=Action(type=ActionType.ALLIN, amount=allin_amount),
                                 reasoning=f"shark: premium (bucket={bucket}), 4-bet shove")

        # Strong: raise
        if bucket >= 5:
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=3.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: strong (bucket={bucket}), raising")

        # Medium: raise often, 3-bet bluff sometimes
        if ActionType.RAISE in valid:
            if random.random() < 0.5:
                amount = self._raise_amount(state, player, multiplier=2.5)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: medium (bucket={bucket}), raising")
            if facing_bet and random.random() < _THREE_BET_BLUFF:
                amount = self._raise_amount(state, player, multiplier=3.0)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: 3-bet bluff (bucket={bucket})")

        if ActionType.CALL in valid:
            return BotAction(action=Action(type=ActionType.CALL),
                             reasoning=f"shark: playable (bucket={bucket}), calling")
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK),
                             reasoning=f"shark: playable (bucket={bucket}), checking")

        return self._default_action(valid, f"shark: bucket={bucket} fallback")

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), state.community_cards, num_simulations=50,
        )
        facing_bet = ActionType.CHECK not in valid

        # Classify draws
        hc = classify_hand_draws((hole[0], hole[1]), list(state.community_cards))
        blocker = (
            has_nut_blocker((hole[0], hole[1]), tuple(state.community_cards))
            if len(state.community_cards) >= 3
            else False
        )

        # --- Very strong hand safety: never fold flush/straight/etc. ---
        if ehs >= 0.75:
            if ActionType.RAISE in valid:
                mult = random.choice([1.0, 1.5, 1.5])
                amount = self._raise_amount(state, player, multiplier=mult)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: monster (ehs={ehs:.2f}), overbet {mult}x")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"shark: monster (ehs={ehs:.2f}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"shark: monster (ehs={ehs:.2f}), slow-play")

        # --- Strong hand: value bet / overbet ---
        if ehs >= 0.65:
            if ActionType.RAISE in valid:
                mult = random.choice([1.0, 1.5, 1.5])  # Overbets more often
                amount = self._raise_amount(state, player, multiplier=mult)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: strong (ehs={ehs:.2f}), overbet {mult}x")
            if ActionType.CALL in valid:
                return BotAction(action=Action(type=ActionType.CALL),
                                 reasoning=f"shark: strong (ehs={ehs:.2f}), calling")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"shark: strong (ehs={ehs:.2f}), slow-play")

        # --- Medium hand with draws: semi-bluff ---
        if ehs >= 0.35:
            if not facing_bet:
                # C-bet as preflop raiser
                if self._was_preflop_raiser and random.random() < _CBET_FREQ and ActionType.RAISE in valid:
                    amount = self._raise_amount(state, player, multiplier=0.65)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"shark: c-bet (ehs={ehs:.2f})")
                # Semi-bluff with draws
                if hc.has_strong_draw and ActionType.RAISE in valid and random.random() < _SEMI_BLUFF_FREQ:
                    amount = self._raise_amount(state, player, multiplier=0.75)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"shark: semi-bluff draw (ehs={ehs:.2f})")
                # Check-raise bluff
                if ActionType.CHECK in valid and random.random() < _CHECK_RAISE_BLUFF:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning=f"shark: check (planning raise)")
                if ActionType.CHECK in valid:
                    return BotAction(action=Action(type=ActionType.CHECK),
                                     reasoning=f"shark: medium (ehs={ehs:.2f}), checking")
            else:
                # Facing bet: raise with draws or call
                if hc.has_strong_draw and ActionType.RAISE in valid and random.random() < 0.40:
                    amount = self._raise_amount(state, player, multiplier=0.8)
                    return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                     reasoning=f"shark: raise draw (ehs={ehs:.2f})")
                if ActionType.CALL in valid:
                    return BotAction(action=Action(type=ActionType.CALL),
                                     reasoning=f"shark: medium (ehs={ehs:.2f}), calling")

        # --- Weak hand: bluff opportunities ---
        if not facing_bet:
            # C-bet bluff as preflop raiser
            if self._was_preflop_raiser and random.random() < _CBET_FREQ * 0.6 and ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=0.55)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: c-bet bluff (ehs={ehs:.2f})")
            # Pure bluff with nut blocker
            if blocker and ActionType.RAISE in valid and random.random() < _PURE_BLUFF_FREQ:
                amount = self._raise_amount(state, player, multiplier=0.7)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: blocker bluff (ehs={ehs:.2f})")
            # Random pure bluff
            if ActionType.RAISE in valid and random.random() < _PURE_BLUFF_FREQ * 0.5:
                amount = self._raise_amount(state, player, multiplier=0.6)
                return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                                 reasoning=f"shark: pure bluff (ehs={ehs:.2f})")
            if ActionType.CHECK in valid:
                return BotAction(action=Action(type=ActionType.CHECK),
                                 reasoning=f"shark: weak (ehs={ehs:.2f}), checking")

        # Facing bet with weak hand: bluff-raise sometimes
        if blocker and ActionType.RAISE in valid and random.random() < _PURE_BLUFF_FREQ * 0.6:
            amount = self._raise_amount(state, player, multiplier=1.0)
            return BotAction(action=Action(type=ActionType.RAISE, amount=amount),
                             reasoning=f"shark: blocker bluff-raise (ehs={ehs:.2f})")

        return BotAction(action=Action(type=ActionType.FOLD),
                         reasoning=f"shark: weak (ehs={ehs:.2f}), folding")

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
        return "Shark (LAG)"

    def _description(self) -> str:
        return "Loose-aggressive with heavy bluffing and nut-blocker plays."
