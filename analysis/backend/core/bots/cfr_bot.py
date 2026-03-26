"""CFR Bot (Lv5) -- GTO strategy lookup.

Loads a pre-trained CFR strategy table and uses it to make decisions.
Maps the current game state to an information set key, looks up the
strategy, and samples an action from the probability distribution.

Falls back to a tight-passive strategy if no strategy file is available.
"""

from __future__ import annotations

import logging
import random
from typing import ClassVar

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.bots.hand_strength import (
    get_preflop_bucket,
    monte_carlo_hand_strength,
)
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.game_state import GameState, Street
from backend.core.solver.abstract_game import (
    NUM_ACTIONS,
    AbstractAction,
    _ACTION_LABELS,
)

logger = logging.getLogger(__name__)

# Street mapping for info set key generation
_STREET_NAMES = {
    Street.PREFLOP: "preflop",
    Street.FLOP: "flop",
    Street.TURN: "turn",
    Street.RIVER: "river",
}

# Map abstract actions to concrete ActionType
_ABSTRACT_TO_CONCRETE = {
    AbstractAction.FOLD: ActionType.FOLD,
    AbstractAction.CHECK: ActionType.CHECK,
    AbstractAction.CALL: ActionType.CALL,
    AbstractAction.RAISE_POT: ActionType.RAISE,
    AbstractAction.ALLIN: ActionType.ALLIN,
}

# Pot multipliers for raise sizing
_RAISE_MULTIPLIERS = {
    AbstractAction.RAISE_POT: 1.0,
}


class CFRBot(BaseBot):
    """Lv5: Counterfactual Regret Minimization based strategy.

    Uses a pre-trained strategy table for near-optimal play.
    Includes multiway pot corrections.
    """

    _strategy_table: ClassVar[dict[str, list[float]] | None] = None
    _strategy_loaded: ClassVar[bool] = False

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._ensure_strategy_loaded()

    @classmethod
    def _ensure_strategy_loaded(cls) -> None:
        """Load strategy table once per process."""
        if cls._strategy_loaded:
            return

        cls._strategy_loaded = True
        try:
            from backend.core.solver.strategy_io import load_strategy, strategy_exists

            if strategy_exists():
                cls._strategy_table, meta = load_strategy()
                logger.info(
                    "CFRBot strategy loaded: %d info sets",
                    len(cls._strategy_table),
                )
            else:
                logger.warning(
                    "No CFR strategy file found. CFRBot will use fallback strategy."
                )
                cls._strategy_table = None
        except Exception:
            logger.exception("Failed to load CFR strategy")
            cls._strategy_table = None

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

        if self._strategy_table is None:
            # Fallback: use hand-strength based strategy
            return self._fallback_decision(state, valid, hole, player)

        # Build info set key from current game state
        info_key = self._build_info_key(state, hole)

        # Look up strategy
        strategy = self._strategy_table.get(info_key)
        if strategy is None:
            # Info set not in table — use nearest match or fallback
            return self._fallback_decision(state, valid, hole, player)

        # Sample abstract action from strategy
        abstract_action = self._sample_from_strategy(strategy, valid)
        concrete = self._abstract_to_concrete(abstract_action, state, player, valid)

        return BotAction(
            action=concrete,
            reasoning=f"cfr: key={info_key[:30]}..., action={abstract_action.name}",
        )

    def _build_info_key(self, state: GameState, hole: tuple) -> str:
        """Build information set key from the real game state.

        Maps the game to the abstract representation used during training.
        """
        # Determine position: 0 = BTN/SB, 1 = BB
        # In multiway, simplify to 0 (in position) vs 1 (out of position)
        position = 0 if "BTN" in state.seats[self.seat - 1].position else 1

        # Hand bucket
        if state.street == Street.PREFLOP:
            bucket = get_preflop_bucket(hole[0], hole[1])
        else:
            ehs = monte_carlo_hand_strength(
                (hole[0], hole[1]), state.community_cards, num_simulations=50,
            )
            bucket = min(int(ehs * 10), 9)

        street_name = _STREET_NAMES.get(state.street, "preflop")

        # Action history: approximate from the game state
        # In a real implementation, we'd track this from the hand start
        # For now, use a simplified encoding based on pot size / stack ratio
        history = self._approximate_history(state)

        return f"{position}|{bucket}|{street_name}|{history}"

    def _approximate_history(self, state: GameState) -> str:
        """Approximate action history from pot size and betting pattern."""
        pot = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        total = pot + street_bets

        # Simple heuristic: encode pot size relative to starting stack
        if total <= state.big_blind * 3:
            return ""  # Limped or min raise
        elif total <= state.big_blind * 10:
            return "h"  # Half-pot action
        elif total <= state.big_blind * 30:
            return "p"  # Pot-size action
        else:
            return "d"  # Large action

    def _sample_from_strategy(
        self, strategy: list[float], valid: list[ActionType],
    ) -> AbstractAction:
        """Sample an abstract action, filtering for valid concrete actions."""
        # Build mapping of which abstract actions are available
        available: list[AbstractAction] = []
        weights: list[float] = []

        for abstract_action in AbstractAction:
            concrete = _ABSTRACT_TO_CONCRETE.get(abstract_action)
            if concrete and concrete in valid and strategy[abstract_action] > 0:
                available.append(abstract_action)
                weights.append(strategy[abstract_action])

        if not available:
            # Fallback: pick a valid action
            if ActionType.CHECK in valid:
                return AbstractAction.CHECK
            if ActionType.CALL in valid:
                return AbstractAction.CALL
            return AbstractAction.FOLD

        # Normalize and sample
        total = sum(weights)
        if total <= 0:
            return random.choice(available)

        r = random.random() * total
        cumulative = 0.0
        for i, a in enumerate(available):
            cumulative += weights[i]
            if r <= cumulative:
                return a
        return available[-1]

    def _abstract_to_concrete(
        self, abstract: AbstractAction, state: GameState,
        player: object, valid: list[ActionType],
    ) -> Action:
        """Convert abstract action to concrete Action with chip amount."""
        concrete_type = _ABSTRACT_TO_CONCRETE.get(abstract, ActionType.FOLD)

        # Ensure the action is valid
        if concrete_type not in valid:
            if ActionType.CHECK in valid:
                return Action(type=ActionType.CHECK)
            if ActionType.CALL in valid:
                return Action(type=ActionType.CALL)
            return Action(type=ActionType.FOLD)

        if concrete_type == ActionType.RAISE:
            multiplier = _RAISE_MULTIPLIERS.get(abstract, 1.0)
            amount = self._calc_raise(state, player, multiplier)
            return Action(type=ActionType.RAISE, amount=amount)

        if concrete_type == ActionType.ALLIN:
            amount = player.current_bet + player.stack
            return Action(type=ActionType.ALLIN, amount=amount)

        return Action(type=concrete_type, amount=0)

    def _calc_raise(self, state: GameState, player: object, multiplier: float) -> int:
        """Calculate raise amount as pot multiplier."""
        pot_total = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        effective_pot = pot_total + street_bets

        min_raise_to = state.current_bet + state.min_raise
        raise_to = int(state.current_bet + effective_pot * multiplier)
        raise_to = max(raise_to, min_raise_to)

        max_raise_to = player.current_bet + player.stack
        raise_to = min(raise_to, max_raise_to)

        return raise_to

    def _fallback_decision(
        self, state: GameState, valid: list[ActionType],
        hole: tuple, player: object,
    ) -> BotAction:
        """Fallback strategy when no CFR table is available.

        Uses hand-strength based approach similar to TightBot but slightly
        more balanced.
        """
        if state.street == Street.PREFLOP:
            bucket = get_preflop_bucket(hole[0], hole[1])
            if bucket >= 6:
                if ActionType.RAISE in valid:
                    amount = self._calc_raise(state, player, 1.0)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=amount),
                        reasoning=f"cfr-fallback: premium preflop bucket={bucket}",
                    )
            if bucket >= 4:
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"cfr-fallback: decent preflop bucket={bucket}",
                    )
                if ActionType.CHECK in valid:
                    return BotAction(
                        action=Action(type=ActionType.CHECK),
                        reasoning=f"cfr-fallback: decent preflop bucket={bucket}",
                    )
        else:
            ehs = monte_carlo_hand_strength(
                (hole[0], hole[1]), state.community_cards, num_simulations=50,
            )
            if ehs >= 0.7:
                if ActionType.RAISE in valid:
                    amount = self._calc_raise(state, player, 0.75)
                    return BotAction(
                        action=Action(type=ActionType.RAISE, amount=amount),
                        reasoning=f"cfr-fallback: strong ehs={ehs:.2f}",
                    )
            if ehs >= 0.4:
                if ActionType.CALL in valid:
                    return BotAction(
                        action=Action(type=ActionType.CALL),
                        reasoning=f"cfr-fallback: decent ehs={ehs:.2f}",
                    )
                if ActionType.CHECK in valid:
                    return BotAction(
                        action=Action(type=ActionType.CHECK),
                        reasoning=f"cfr-fallback: decent ehs={ehs:.2f}",
                    )

        return self._default_action(valid, "cfr-fallback: weak hand")

    def _default_action(self, valid: list[ActionType], reasoning: str) -> BotAction:
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK), reasoning=reasoning)
        if ActionType.FOLD in valid:
            return BotAction(action=Action(type=ActionType.FOLD), reasoning=reasoning)
        return BotAction(
            action=Action(type=valid[0], amount=0), reasoning=reasoning,
        )

    def _display_name(self) -> str:
        return "CFR Bot (Lv5)"

    def _description(self) -> str:
        return "Counterfactual Regret Minimization for near-optimal play."
