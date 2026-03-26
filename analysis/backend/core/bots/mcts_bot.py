"""MCTS Bot (Lv4) -- Monte Carlo Tree Search.

Runs real-time MCTS simulations at each decision point.
Uses UCT (Upper Confidence Bound for Trees) to balance
exploration and exploitation.

No pre-training required — computes strategy on-the-fly.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from backend.core.bots.base_bot import BaseBot, BotAction
from backend.core.bots.hand_strength import monte_carlo_hand_strength
from backend.core.engine.actions import Action, ActionType
from backend.core.engine.deck import Card, Suit
from backend.core.engine.game_state import GameState, Street
from backend.core.engine.hand_evaluator import compare_hands, evaluate_hand

# UCT exploration constant
UCT_C = 1.4

# Default simulation count (reduced for batch speed; quality still good enough)
DEFAULT_SIMULATIONS = 150

# Full deck for random dealing
_ALL_CARDS: list[Card] = [Card(rank=r, suit=s) for s in Suit for r in range(2, 15)]


@dataclass
class MCTSNode:
    """A node in the MCTS search tree."""

    action: ActionType | None  # Action that led to this node
    amount: int  # Raise/allin amount
    visits: int = 0
    total_value: float = 0.0
    children: list["MCTSNode"] = field(default_factory=list)

    @property
    def avg_value(self) -> float:
        return self.total_value / self.visits if self.visits > 0 else 0.0

    def uct_value(self, parent_visits: int) -> float:
        if self.visits == 0:
            return float("inf")
        exploitation = self.avg_value
        exploration = UCT_C * math.sqrt(math.log(parent_visits) / self.visits)
        return exploitation + exploration


class MCTSBot(BaseBot):
    """Lv4: Monte Carlo Tree Search based strategy.

    At each decision:
    1. Build child nodes for each valid action
    2. Run N simulations using UCT selection
    3. Pick the action with the highest average value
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

        num_sims = self.config.custom_params.get("simulations", DEFAULT_SIMULATIONS)

        # Build root with children for each valid action
        root = MCTSNode(action=None, amount=0)
        for action_type in valid:
            amount = 0
            if action_type == ActionType.RAISE:
                amount = self._calc_raise(state, player, 1.0)
            elif action_type == ActionType.ALLIN:
                amount = player.current_bet + player.stack
            root.children.append(MCTSNode(action=action_type, amount=amount))

        # Add multiple raise sizing options
        if ActionType.RAISE in valid:
            for mult in [0.5, 2.0]:
                amount = self._calc_raise(state, player, mult)
                root.children.append(MCTSNode(action=ActionType.RAISE, amount=amount))

        # Run simulations
        for _ in range(num_sims):
            self._simulate(root, state, hole, player)

        # Pick best child by average value
        best = max(root.children, key=lambda c: c.avg_value if c.visits > 0 else -999)

        return BotAction(
            action=Action(type=best.action, amount=best.amount),
            reasoning=f"mcts: {best.visits} visits, avg={best.avg_value:.3f}",
        )

    def _simulate(
        self, root: MCTSNode, state: GameState,
        hole: tuple, player: object,
    ) -> None:
        """Run one MCTS simulation from the root."""
        # Selection: pick child using UCT
        child = self._select(root)

        # Simulation: evaluate position via MC rollout
        value = self._rollout(state, hole, child.action, child.amount)

        # Backpropagation
        child.visits += 1
        child.total_value += value
        root.visits += 1

    def _select(self, root: MCTSNode) -> MCTSNode:
        """Select a child node using UCT."""
        return max(root.children, key=lambda c: c.uct_value(root.visits))

    def _rollout(
        self, state: GameState, hole: tuple,
        action: ActionType, amount: int,
    ) -> float:
        """Estimate the value of taking an action via Monte Carlo rollout.

        Simulates a random continuation of the hand and returns
        a normalized payoff value in [-1, 1].
        """
        if action == ActionType.FOLD:
            return -0.1  # Small penalty for folding

        # Calculate current investment
        player = state.seats[self.seat - 1]
        current_investment = player.current_bet

        # After action investment
        if action == ActionType.CHECK:
            extra_investment = 0
        elif action == ActionType.CALL:
            extra_investment = state.current_bet - player.current_bet
        elif action == ActionType.RAISE:
            extra_investment = amount - player.current_bet
        elif action == ActionType.ALLIN:
            extra_investment = player.stack
        else:
            extra_investment = 0

        total_investment = current_investment + extra_investment

        # Estimate hand strength
        community = state.community_cards
        ehs = monte_carlo_hand_strength(
            (hole[0], hole[1]), community, num_simulations=20,
        )

        # Count active opponents
        active_opponents = sum(
            1 for ps in state.seats
            if ps.is_active and not ps.is_eliminated and ps.seat != self.seat
        )

        # Adjust for multiway (winning probability decreases with more opponents)
        if active_opponents > 1:
            adjusted_ehs = ehs ** active_opponents
        else:
            adjusted_ehs = ehs

        # Pot odds calculation
        pot = sum(p.amount for p in state.pots)
        street_bets = sum(ps.current_bet for ps in state.seats)
        total_pot = pot + street_bets + extra_investment

        if total_investment > 0:
            ev = adjusted_ehs * total_pot - (1 - adjusted_ehs) * total_investment
            # Normalize to [-1, 1] range
            stack = player.stack + player.current_bet
            if stack > 0:
                return max(-1.0, min(1.0, ev / stack))
            return 0.0
        else:
            # Free check / no investment
            return adjusted_ehs * 0.5  # Small positive value for being in the pot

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

    def _default_action(self, valid: list[ActionType], reasoning: str) -> BotAction:
        if ActionType.CHECK in valid:
            return BotAction(action=Action(type=ActionType.CHECK), reasoning=reasoning)
        if ActionType.FOLD in valid:
            return BotAction(action=Action(type=ActionType.FOLD), reasoning=reasoning)
        return BotAction(
            action=Action(type=valid[0], amount=0), reasoning=reasoning,
        )

    def _display_name(self) -> str:
        return "MCTS Bot (Lv4)"

    def _description(self) -> str:
        return "Monte Carlo Tree Search for advanced play."
