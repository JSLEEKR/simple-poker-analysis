"""Real-time CFR+ / DCFR solver for subgame trees.

Runs time-budgeted Discount CFR (DCFR) iterations over a SubgameNode tree
to produce a near-equilibrium strategy at the root.

Leaf nodes are evaluated using range-weighted equity: for each opponent
combo, we compare the bot's specific hand against it using the hand
evaluator, then average the results weighted uniformly.

Usage::

    solver = RealtimeSolver(tree, bot_hole, opp_combos, community, config)
    solver.solve(time_budget_sec=1.5)
    strategy = solver.get_root_strategy()
"""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from itertools import combinations

from backend.core.engine.deck import Card, Suit
from backend.core.engine.game_state import Street
from backend.core.engine.hand_evaluator import fast_hand_rank
from backend.core.solver.subgame import (
    SubgameActionLabel,
    SubgameNode,
    NUM_SUBGAME_ACTIONS,
)

logger = logging.getLogger(__name__)

# All cards for board run-out sampling
_ALL_CARDS: list[Card] = [Card(rank=r, suit=s) for s in Suit for r in range(2, 15)]


def _fast_sample(population: list, k: int) -> list:
    """Fast random sample without replacement (Fisher-Yates partial)."""
    n = len(population)
    if k >= n:
        return list(population)
    result = list(population)
    for i in range(k):
        j = random.randint(i, n - 1)
        result[i], result[j] = result[j], result[i]
    return result[:k]


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class SolverConfig:
    """Configuration for the real-time solver."""
    max_iterations: int = 200
    min_iterations: int = 20           # minimum before trusting result
    dcfr_alpha: float = 1.5           # positive-regret discount
    dcfr_beta: float = 0.0            # negative-regret discount
    dcfr_gamma: float = 2.0           # strategy discount
    equity_samples: int = 5           # MC samples for incomplete boards
    max_opp_combos: int = 10          # cap opponent combos for leaf eval


# ---------------------------------------------------------------------------
# Per-node solver data
# ---------------------------------------------------------------------------

class _NodeData:
    """Regret and strategy accumulators for one node."""
    __slots__ = ("cumulative_regret", "cumulative_strategy", "num_actions")

    def __init__(self, num_actions: int) -> None:
        self.num_actions = num_actions
        self.cumulative_regret: list[float] = [0.0] * num_actions
        self.cumulative_strategy: list[float] = [0.0] * num_actions

    def current_strategy(self) -> list[float]:
        """Regret-matching: convert positive regrets to a probability dist."""
        pos_regrets = [max(r, 0.0) for r in self.cumulative_regret]
        total = sum(pos_regrets)
        if total > 0:
            return [r / total for r in pos_regrets]
        # Uniform over all actions
        n = self.num_actions
        return [1.0 / n] * n

    def average_strategy(self) -> list[float]:
        """Return the time-averaged strategy."""
        total = sum(self.cumulative_strategy)
        if total > 0:
            return [s / total for s in self.cumulative_strategy]
        n = self.num_actions
        return [1.0 / n] * n


# ---------------------------------------------------------------------------
# Solver
# ---------------------------------------------------------------------------

class RealtimeSolver:
    """Time-budgeted DCFR solver over a SubgameNode tree."""

    def __init__(
        self,
        tree: SubgameNode,
        bot_hole: tuple[Card, Card],
        opp_combos: list[tuple[Card, Card]],
        community: tuple[Card, ...],
        config: SolverConfig | None = None,
    ) -> None:
        self.tree = tree
        self.bot_hole = bot_hole
        self.community = community
        self.config = config or SolverConfig()

        # Cap opponent combos to avoid expensive leaf evaluations
        import random as _rng
        if len(opp_combos) > self.config.max_opp_combos:
            self.opp_combos = _rng.sample(opp_combos, self.config.max_opp_combos)
        else:
            self.opp_combos = opp_combos

        # Pre-compute dead cards and remaining deck (avoid per-leaf recomputation)
        self._dead: frozenset[Card] = frozenset(bot_hole) | frozenset(community)
        self._board: list[Card] = list(community)
        self._cards_needed: int = 5 - len(self._board)

        # Pre-compute bot's hand rank on complete board (river optimization)
        self._bot_rank_river: int = 0
        if self._cards_needed == 0:
            self._bot_rank_river = fast_hand_rank(
                list(bot_hole) + self._board,
            )

        # Pre-filter valid opponent combos (exclude those conflicting with dead cards)
        self._valid_opp_combos: list[tuple[Card, Card]] = [
            opp for opp in self.opp_combos
            if opp[0] not in self._dead and opp[1] not in self._dead
        ]

        # Node ID → solver data.  Key = id(node)
        self._data: dict[int, _NodeData] = {}

        # Leaf value cache: (leaf_id) → value for player 0
        self._leaf_cache: dict[int, float] = {}

        self._iterations = 0
        self._deadline: float = 0.0  # set in solve()

    # --- Public API ----------------------------------------------------------

    def solve(self, time_budget_sec: float) -> int:
        """Run DCFR iterations within the time budget.

        Returns the number of iterations completed.
        Leaf values are precomputed before iteration loop for speed.
        """
        self._deadline = time.monotonic() + time_budget_sec

        # Precompute all leaf values upfront so CFR iterations are pure math
        self._precompute_leaves(self.tree)

        it = 0
        while it < self.config.max_iterations:
            if time.monotonic() >= self._deadline:
                break

            # Traverse for player 0 (bot)
            self._cfr_traverse(self.tree, 1.0, 1.0, it)
            it += 1

            # Check time every 5 iterations
            if it % 5 == 0 and time.monotonic() >= self._deadline:
                break

        # Apply DCFR discounting
        if it > 1:
            self._apply_discounting(it)

        self._iterations = it
        logger.debug("RealtimeSolver: %d iterations in %.3fs", it, time_budget_sec)
        return it

    def get_root_strategy(self) -> list[float]:
        """Return the averaged strategy at the root node."""
        data = self._data.get(id(self.tree))
        if data is None:
            n = len(self.tree.actions)
            return [1.0 / n] * n if n > 0 else []
        return data.average_strategy()

    @property
    def iterations(self) -> int:
        return self._iterations

    # --- CFR traversal -------------------------------------------------------

    def _cfr_traverse(
        self,
        node: SubgameNode,
        pi_0: float,      # reach probability for player 0
        pi_1: float,      # reach probability for player 1
        iteration: int,
    ) -> float:
        """Recursive CFR traversal. Returns expected value for player 0."""

        if node.is_terminal:
            return node.terminal_value

        if node.is_leaf:
            cached = self._leaf_cache.get(id(node))
            if cached is not None:
                return cached
            # Should have been precomputed
            val = self._evaluate_leaf(node)
            self._leaf_cache[id(node)] = val
            return val

        n_actions = len(node.actions)
        if n_actions == 0:
            return 0.0

        # Get or create node data
        data = self._data.get(id(node))
        if data is None:
            data = _NodeData(n_actions)
            self._data[id(node)] = data

        strategy = data.current_strategy()

        if node.player == 0:
            # Bot node: compute value for each action
            action_values = [0.0] * n_actions
            node_value = 0.0

            for i in range(n_actions):
                child = node.children.get(i)
                if child is None:
                    continue
                action_values[i] = self._cfr_traverse(
                    child, pi_0 * strategy[i], pi_1, iteration,
                )
                node_value += strategy[i] * action_values[i]

            # Update regrets (weighted by opponent reach)
            for i in range(n_actions):
                regret = action_values[i] - node_value
                data.cumulative_regret[i] += pi_1 * regret

            # Update strategy sum (weighted by own reach)
            for i in range(n_actions):
                data.cumulative_strategy[i] += pi_0 * strategy[i]

            return node_value

        else:
            # Opponent node: sample from strategy (external sampling variant)
            # For full CFR, compute all action values
            action_values = [0.0] * n_actions
            node_value = 0.0

            for i in range(n_actions):
                child = node.children.get(i)
                if child is None:
                    continue
                action_values[i] = self._cfr_traverse(
                    child, pi_0, pi_1 * strategy[i], iteration,
                )
                node_value += strategy[i] * action_values[i]

            # Update regrets (weighted by bot's reach)
            for i in range(n_actions):
                regret = action_values[i] - node_value
                data.cumulative_regret[i] += pi_0 * regret

            # Update strategy sum
            for i in range(n_actions):
                data.cumulative_strategy[i] += pi_1 * strategy[i]

            return node_value

    # --- Leaf precomputation & evaluation ------------------------------------

    def _precompute_leaves(self, node: SubgameNode) -> None:
        """Walk tree once and compute all leaf values upfront."""
        if node.is_terminal:
            return
        if node.is_leaf:
            if id(node) not in self._leaf_cache:
                self._leaf_cache[id(node)] = self._evaluate_leaf(node)
            return
        for child in node.children.values():
            self._precompute_leaves(child)

    def _evaluate_leaf(self, node: SubgameNode) -> float:
        """Compute range-weighted equity at a leaf node.

        Uses fast_hand_rank (integer comparison) and caches the bot's
        hand evaluation across opponent combos.
        Returns EV for player 0 scaled to the leaf pot.
        """
        if not self._valid_opp_combos:
            return 0.0

        board = self._board
        cards_needed = self._cards_needed
        bot_hole_list = list(self.bot_hole)

        wins = 0.0
        total = 0

        if cards_needed == 0:
            # RIVER: bot rank already precomputed in __init__
            bot_rank = self._bot_rank_river

            for opp_hand in self._valid_opp_combos:
                opp_rank = fast_hand_rank([opp_hand[0], opp_hand[1]] + board)
                if bot_rank > opp_rank:
                    wins += 1.0
                elif bot_rank == opp_rank:
                    wins += 0.5
                total += 1
        else:
            # FLOP/TURN: MC sampling with fast_hand_rank
            samples_per_combo = self.config.equity_samples
            dead = self._dead

            for opp_hand in self._valid_opp_combos:
                opp_dead = dead | frozenset(opp_hand)
                remaining = [c for c in _ALL_CARDS if c not in opp_dead]
                n_samples = min(samples_per_combo, len(remaining))
                sub_wins = 0.0

                for _ in range(n_samples):
                    runout = _fast_sample(remaining, cards_needed)
                    full_board = board + runout
                    bot_rank = fast_hand_rank(bot_hole_list + full_board)
                    opp_rank = fast_hand_rank(
                        [opp_hand[0], opp_hand[1]] + full_board,
                    )
                    if bot_rank > opp_rank:
                        sub_wins += 1.0
                    elif bot_rank == opp_rank:
                        sub_wins += 0.5

                wins += sub_wins / n_samples
                total += 1

        if total == 0:
            return 0.0

        equity = wins / total
        half_pot = node.pot / 2.0
        return (2.0 * equity - 1.0) * half_pot

    # --- DCFR discounting ----------------------------------------------------

    def _apply_discounting(self, iteration: int) -> None:
        """Apply DCFR discount factors to accumulated regrets and strategies."""
        if iteration <= 1:
            return

        t = float(iteration)
        alpha = self.config.dcfr_alpha
        beta = self.config.dcfr_beta
        gamma = self.config.dcfr_gamma

        # Positive regret multiplier: t^alpha / (t^alpha + 1)
        pos_mult = (t ** alpha) / (t ** alpha + 1.0)
        # Negative regret multiplier: t^beta / (t^beta + 1)
        neg_mult = (t ** beta) / (t ** beta + 1.0)
        # Strategy multiplier: (t / (t + 1))^gamma
        strat_mult = ((t / (t + 1.0)) ** gamma)

        for data in self._data.values():
            for i in range(data.num_actions):
                r = data.cumulative_regret[i]
                if r > 0:
                    data.cumulative_regret[i] = r * pos_mult
                else:
                    data.cumulative_regret[i] = r * neg_mult

                data.cumulative_strategy[i] *= strat_mult
