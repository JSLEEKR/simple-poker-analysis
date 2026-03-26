"""Aggressive Bot (Lv3) -- Rule-based loose-aggressive strategy.

Plays ~40% of hands preflop with frequent raises.
Postflop: C-bets frequently, semi-bluffs with draws, occasional pure bluffs.
Pressure-oriented play style.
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


# Preflop: play buckets 2-7 (~top 40% of hands)
_PREFLOP_PLAY_THRESHOLD = 2

# Postflop thresholds
_STRONG_HAND = 0.65
_MEDIUM_HAND = 0.35
# Below _MEDIUM_HAND -> bluff candidate

# Bluff / semi-bluff probabilities
_CBET_FREQ = 0.65         # C-bet frequency
_SEMI_BLUFF_FREQ = 0.45   # Semi-bluff with medium hands
_PURE_BLUFF_FREQ = 0.20   # Pure bluff with weak hands
_THREE_BET_BLUFF = 0.10   # 3-bet bluff frequency preflop


class AggressiveBot(BaseBot):
    """Lv3: Loose-aggressive strategy.

    - Preflop: ~40% hands, frequent raises, occasional 3-bet bluffs.
    - Postflop: C-bets often, semi-bluffs draws, occasional pure bluffs.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._was_preflop_raiser = False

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
            result = self._preflop_decision(state, valid, hole, player)
            # Track if we raised preflop (for C-bet logic)
            if result.action.type in (ActionType.RAISE, ActionType.ALLIN):
                self._was_preflop_raiser = True
            return result
        else:
            return self._postflop_decision(state, valid, hole, player)

    def _preflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        bucket = get_preflop_bucket(hole[0], hole[1])

        if bucket < _PREFLOP_PLAY_THRESHOLD:
            # Very weak hand: fold (or check if free)
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"lag: trash hand (bucket={bucket}), checking",
                )
            # Occasional steal attempt with weak hands from late position
            if bucket >= 1 and ActionType.RAISE in valid and random.random() < 0.08:
                amount = self._raise_amount(state, player, multiplier=2.5)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"lag: steal attempt (bucket={bucket})",
                )
            return BotAction(
                action=Action(type=ActionType.FOLD),
                reasoning=f"lag: trash hand (bucket={bucket}), folding",
            )

        # Playable hand
        facing_bet = ActionType.CHECK not in valid

        if bucket >= 7:
            # Premium: raise or re-raise
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=3.5)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"lag: premium (bucket={bucket}), raising big",
                )
            if ActionType.ALLIN in valid and random.random() < 0.15:
                allin_amount = player.current_bet + player.stack
                return BotAction(
                    action=Action(type=ActionType.ALLIN, amount=allin_amount),
                    reasoning=f"lag: premium (bucket={bucket}), all-in",
                )

        if bucket >= 5:
            # Strong: usually raise
            if ActionType.RAISE in valid:
                amount = self._raise_amount(state, player, multiplier=2.5)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"lag: strong (bucket={bucket}), raising",
                )

        if bucket >= 3:
            # Medium: raise sometimes, call sometimes
            if ActionType.RAISE in valid and random.random() < 0.4:
                amount = self._raise_amount(state, player, multiplier=2.2)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"lag: medium (bucket={bucket}), raising",
                )
            # 3-bet bluff
            if facing_bet and ActionType.RAISE in valid and random.random() < _THREE_BET_BLUFF:
                amount = self._raise_amount(state, player, multiplier=3.0)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"lag: 3-bet bluff (bucket={bucket})",
                )

        # Playable: call
        if ActionType.CALL in valid:
            return BotAction(
                action=Action(type=ActionType.CALL),
                reasoning=f"lag: playable (bucket={bucket}), calling",
            )
        if ActionType.CHECK in valid:
            return BotAction(
                action=Action(type=ActionType.CHECK),
                reasoning=f"lag: playable (bucket={bucket}), checking",
            )

        return self._default_action(valid, f"lag: bucket={bucket} fallback")

    def _postflop_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), state.community_cards, num_simulations=50,
        )

        facing_bet = ActionType.CHECK not in valid

        if ehs >= _STRONG_HAND:
            # Strong hand: value bet / raise aggressively
            if ActionType.RAISE in valid:
                mult = random.choice([0.7, 1.0, 1.5])
                amount = self._raise_amount(state, player, multiplier=mult)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"lag: strong postflop (ehs={ehs:.2f}), raising {mult}x pot",
                )
            if ActionType.CALL in valid:
                return BotAction(
                    action=Action(type=ActionType.CALL),
                    reasoning=f"lag: strong postflop (ehs={ehs:.2f}), calling",
                )
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"lag: strong postflop (ehs={ehs:.2f}), slow-play check",
                )

        if ehs >= _MEDIUM_HAND:
            # Medium hand: semi-bluff or check-call
            if not facing_bet:
                # C-bet if we were preflop raiser
                if self._was_preflop_raiser and random.random() < _CBET_FREQ:
                    if ActionType.RAISE in valid:
                        amount = self._raise_amount(state, player, multiplier=0.6)
                        return BotAction(
                            action=Action(type=ActionType.RAISE, amount=amount),
                            reasoning=f"lag: c-bet (ehs={ehs:.2f})",
                        )
                # Semi-bluff
                if ActionType.RAISE in valid and random.random() < _SEMI_BLUFF_FREQ:
                    amount = self._raise_amount(state, player, multiplier=0.5)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=amount),
                        reasoning=f"lag: semi-bluff (ehs={ehs:.2f})",
                    )
                if ActionType.CHECK in valid:
                    return BotAction(
                        action=Action(type=ActionType.CHECK),
                        reasoning=f"lag: medium postflop (ehs={ehs:.2f}), checking",
                    )
            else:
                # Facing bet: call or raise
                if ActionType.RAISE in valid and random.random() < 0.25:
                    amount = self._raise_amount(state, player, multiplier=0.7)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=amount),
                        reasoning=f"lag: float raise (ehs={ehs:.2f})",
                    )
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"lag: medium postflop (ehs={ehs:.2f}), calling",
                    )

        # Weak hand: bluff or fold
        if not facing_bet:
            # C-bet bluff
            if self._was_preflop_raiser and random.random() < _CBET_FREQ * 0.5:
                if ActionType.RAISE in valid:
                    amount = self._raise_amount(state, player, multiplier=0.5)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=amount),
                        reasoning=f"lag: c-bet bluff (ehs={ehs:.2f})",
                    )
            # Pure bluff
            if ActionType.RAISE in valid and random.random() < _PURE_BLUFF_FREQ:
                amount = self._raise_amount(state, player, multiplier=0.6)
                return BotAction(
                    action=Action(type=ActionType.RAISE, amount=amount),
                    reasoning=f"lag: pure bluff (ehs={ehs:.2f})",
                )
            if ActionType.CHECK in valid:
                return BotAction(
                    action=Action(type=ActionType.CHECK),
                    reasoning=f"lag: weak postflop (ehs={ehs:.2f}), checking",
                )

        # Facing bet with weak hand: mostly fold, sometimes bluff-raise
        if ActionType.RAISE in valid and random.random() < _PURE_BLUFF_FREQ * 0.5:
            amount = self._raise_amount(state, player, multiplier=1.0)
            return BotAction(
                action=Action(type=ActionType.RAISE, amount=amount),
                reasoning=f"lag: bluff raise (ehs={ehs:.2f})",
            )
        return BotAction(
            action=Action(type=ActionType.FOLD),
            reasoning=f"lag: weak postflop (ehs={ehs:.2f}), folding",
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
        return "Aggressive Bot (Lv3)"

    def _description(self) -> str:
        return "Loose-aggressive with frequent raises and bluffs."
