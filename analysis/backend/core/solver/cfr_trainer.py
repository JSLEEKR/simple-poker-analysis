"""External Sampling MCCFR (ES-MCCFR) trainer with CFR+ variant.

This is the core learning algorithm. It traverses the game tree using
external sampling: the traverser explores ALL actions, while the
opponent samples ONE action from the current strategy.

CFR+ modification: negative cumulative regrets are clamped to 0,
which provides faster convergence.

Usage:
    trainer = CFRTrainer()
    trainer.train(iterations=50_000_000)
    strategy = trainer.get_average_strategy()
"""

from __future__ import annotations

import logging
import random
from collections import defaultdict

from backend.core.solver.abstract_game import (
    NUM_ACTIONS,
    AbstractAction,
    AbstractState,
    apply_action,
    get_info_set_key,
    get_terminal_value,
    get_valid_actions,
    new_hand,
)

logger = logging.getLogger(__name__)


class InfoSetData:
    """Data stored per information set.

    Attributes:
        cumulative_regret: Accumulated counterfactual regrets per action.
        cumulative_strategy: Accumulated strategy weights per action.
    """

    __slots__ = ("cumulative_regret", "cumulative_strategy")

    def __init__(self) -> None:
        self.cumulative_regret: list[float] = [0.0] * NUM_ACTIONS
        self.cumulative_strategy: list[float] = [0.0] * NUM_ACTIONS

    def get_strategy(self, valid_actions: list[AbstractAction]) -> list[float]:
        """Compute the current strategy via regret matching.

        Returns a probability distribution over all NUM_ACTIONS actions.
        Invalid actions get probability 0.
        """
        strategy = [0.0] * NUM_ACTIONS
        valid_set = set(valid_actions)

        # Sum positive regrets for valid actions
        normalizer = 0.0
        for a in valid_actions:
            r = max(0.0, self.cumulative_regret[a])
            strategy[a] = r
            normalizer += r

        if normalizer > 0:
            for a in range(NUM_ACTIONS):
                strategy[a] /= normalizer
        else:
            # Uniform over valid actions
            n = len(valid_actions)
            for a in valid_actions:
                strategy[a] = 1.0 / n

        return strategy

    def get_average_strategy(self, valid_actions: list[AbstractAction]) -> list[float]:
        """Compute the average strategy (converges to Nash equilibrium).

        This is the strategy that should be used at runtime.
        """
        strategy = [0.0] * NUM_ACTIONS
        normalizer = 0.0
        for a in valid_actions:
            normalizer += self.cumulative_strategy[a]

        if normalizer > 0:
            for a in valid_actions:
                strategy[a] = self.cumulative_strategy[a] / normalizer
        else:
            n = len(valid_actions)
            for a in valid_actions:
                strategy[a] = 1.0 / n

        return strategy


class CFRTrainer:
    """External Sampling MCCFR trainer.

    Attributes:
        info_sets: dict mapping info set key -> InfoSetData.
    """

    def __init__(self, stack_bb: int = 100, sb: int = 1, bb: int = 2) -> None:
        self.info_sets: dict[str, InfoSetData] = {}
        self.stack_bb = stack_bb
        self.sb = sb
        self.bb = bb
        self._iteration = 0

    def _get_info_set(self, key: str) -> InfoSetData:
        """Get or create info set data for a key."""
        if key not in self.info_sets:
            self.info_sets[key] = InfoSetData()
        return self.info_sets[key]

    def train(
        self,
        iterations: int,
        checkpoint_callback: callable | None = None,
        checkpoint_interval: int = 1_000_000,
    ) -> None:
        """Run the training loop for the specified number of iterations.

        Each iteration:
        1. Deal a fresh hand (sample chance node)
        2. Run ES-MCCFR for player 0 as traverser
        3. Run ES-MCCFR for player 1 as traverser
        """
        for i in range(iterations):
            self._iteration = i + 1

            # Alternate traverser
            for traverser in (0, 1):
                state = new_hand(self.stack_bb, self.sb, self.bb)
                self._cfr(state, traverser)

            if (i + 1) % checkpoint_interval == 0:
                logger.info(
                    "CFR iteration %d/%d, info sets: %d",
                    i + 1, iterations, len(self.info_sets),
                )
                if checkpoint_callback:
                    checkpoint_callback(self, i + 1)

    def _cfr(self, state: AbstractState, traverser: int) -> float:
        """Recursive ES-MCCFR traversal.

        Args:
            state: Current game state.
            traverser: The player whose regrets we're updating (0 or 1).

        Returns:
            Expected value (counterfactual value) for the traverser.
        """
        if state.is_terminal:
            return get_terminal_value(state, traverser)

        current = state.current_player
        valid_actions = get_valid_actions(state)

        if not valid_actions:
            # Edge case: no valid actions, treat as terminal
            return get_terminal_value(state, traverser)

        info_key = get_info_set_key(state, current)
        info_set = self._get_info_set(info_key)
        strategy = info_set.get_strategy(valid_actions)

        if current == traverser:
            # Traverser node: explore ALL actions
            action_values = [0.0] * NUM_ACTIONS
            node_value = 0.0

            for action in valid_actions:
                # Deep copy state for each action branch
                child = _copy_state(state)
                child = apply_action(child, action)
                action_values[action] = self._cfr(child, traverser)
                node_value += strategy[action] * action_values[action]

            # Update regrets (CFR+: clamp negatives to 0)
            for action in valid_actions:
                regret = action_values[action] - node_value
                info_set.cumulative_regret[action] = max(
                    0.0,  # CFR+ clamping
                    info_set.cumulative_regret[action] + regret,
                )

            # Accumulate strategy
            for action in valid_actions:
                info_set.cumulative_strategy[action] += strategy[action]

            return node_value

        else:
            # Opponent node: sample ONE action from strategy
            sampled_action = _sample_action(strategy, valid_actions)
            child = apply_action(state, sampled_action)
            return self._cfr(child, traverser)

    def get_average_strategy_table(self) -> dict[str, list[float]]:
        """Extract the average strategy for all info sets.

        Returns dict: info_set_key -> probability distribution over actions.
        """
        table = {}
        for key, info_set in self.info_sets.items():
            # Reconstruct valid actions from cumulative data
            valid = []
            for a in range(NUM_ACTIONS):
                if info_set.cumulative_strategy[a] > 0 or info_set.cumulative_regret[a] != 0:
                    valid.append(AbstractAction(a))
            if not valid:
                continue
            table[key] = info_set.get_average_strategy(valid)
        return table


def _copy_state(state: AbstractState) -> AbstractState:
    """Create a shallow copy of state suitable for CFR branching.

    Immutable data (tuples, pre-computed buckets) is shared.
    """
    return AbstractState(
        stacks=list(state.stacks),
        pot=state.pot,
        bets=list(state.bets),
        buckets=state.buckets,        # Shared (read-only during traversal)
        hole_cards=state.hole_cards,   # Shared (immutable tuples)
        all_board=state.all_board,     # Shared (immutable tuple)
        board_dealt=state.board_dealt,
        street=state.street,
        action_history=[list(sa) for sa in state.action_history],
        raises_this_street=state.raises_this_street,
        current_player=state.current_player,
        is_terminal=state.is_terminal,
        winner=state.winner,
    )


def _sample_action(strategy: list[float], valid_actions: list[AbstractAction]) -> AbstractAction:
    """Sample an action from the strategy distribution."""
    r = random.random()
    cumulative = 0.0
    for action in valid_actions:
        cumulative += strategy[action]
        if r <= cumulative:
            return action
    return valid_actions[-1]  # Fallback


# ---------------------------------------------------------------------------
# Kuhn Poker verification (for unit testing)
# ---------------------------------------------------------------------------

class KuhnState:
    """Simple Kuhn Poker state for CFR verification.

    3 cards: J(0), Q(1), K(2). 2 players, 1 ante each.
    Actions: check(0) or bet(1).
    """

    def __init__(self, cards: tuple[int, int]) -> None:
        self.cards = cards  # (p0_card, p1_card)
        self.history: list[int] = []
        self.current_player = 0

    @property
    def is_terminal(self) -> bool:
        h = self.history
        if len(h) < 2:
            return False
        if h == [0, 0]:
            return True  # check-check
        if h == [0, 1, 0]:
            return True  # check-bet-fold
        if h == [0, 1, 1]:
            return True  # check-bet-call
        if h == [1, 0]:
            return True  # bet-fold
        if h == [1, 1]:
            return True  # bet-call
        return len(h) >= 3

    def payoff(self, player: int) -> float:
        """Return payoff for the given player."""
        h = self.history
        if h == [0, 0]:
            # Check-check: higher card wins 1
            winner = 0 if self.cards[0] > self.cards[1] else 1
            return 1.0 if player == winner else -1.0
        if h == [0, 1, 0]:
            # Check-bet-fold: player 1 wins 1
            return 1.0 if player == 1 else -1.0
        if h == [0, 1, 1]:
            # Check-bet-call: higher card wins 2
            winner = 0 if self.cards[0] > self.cards[1] else 1
            return 2.0 if player == winner else -2.0
        if h == [1, 0]:
            # Bet-fold: player 0 wins 1
            return 1.0 if player == 0 else -1.0
        if h == [1, 1]:
            # Bet-call: higher card wins 2
            winner = 0 if self.cards[0] > self.cards[1] else 1
            return 2.0 if player == winner else -2.0
        return 0.0


class KuhnCFRTrainer:
    """CFR trainer for Kuhn Poker (verification).

    Known Nash equilibrium for player 0:
    - J: bet ~1/3, check ~2/3; facing bet: always fold
    - Q: check always; facing bet: call 1/3
    - K: bet ~3x alpha, check rest; facing bet: always call
    Where alpha ∈ [0, 1/3], typically alpha = 1/3.
    """

    CARD_NAMES = ["J", "Q", "K"]

    def __init__(self) -> None:
        self.info_sets: dict[str, InfoSetData] = {}

    def _get_info_set(self, key: str) -> InfoSetData:
        if key not in self.info_sets:
            self.info_sets[key] = InfoSetData()
        return self.info_sets[key]

    def train(self, iterations: int = 100_000) -> dict[str, list[float]]:
        """Train on Kuhn Poker and return average strategies."""
        cards = [0, 1, 2]

        for i in range(iterations):
            random.shuffle(cards)
            deal = (cards[0], cards[1])

            for traverser in (0, 1):
                state = KuhnState(deal)
                self._cfr(state, traverser)

        return self._get_strategies()

    def _cfr(self, state: KuhnState, traverser: int) -> float:
        if state.is_terminal:
            return state.payoff(traverser)

        p = state.current_player
        card = state.cards[p]
        info_key = f"{self.CARD_NAMES[card]}|{''.join(map(str, state.history))}"

        info_set = self._get_info_set(info_key)
        # Kuhn uses actions 0 (check/fold) and 1 (bet/call)
        valid = [AbstractAction(0), AbstractAction(1)]
        strategy = info_set.get_strategy(valid)

        if p == traverser:
            action_values = [0.0, 0.0]
            node_value = 0.0

            for action_idx in (0, 1):
                child = KuhnState(state.cards)
                child.history = list(state.history) + [action_idx]
                child.current_player = 1 - p
                action_values[action_idx] = self._cfr(child, traverser)
                node_value += strategy[action_idx] * action_values[action_idx]

            for action_idx in (0, 1):
                regret = action_values[action_idx] - node_value
                info_set.cumulative_regret[action_idx] = max(
                    0.0, info_set.cumulative_regret[action_idx] + regret,
                )
            for action_idx in (0, 1):
                info_set.cumulative_strategy[action_idx] += strategy[action_idx]

            return node_value
        else:
            # Sample one action
            r = random.random()
            action_idx = 0 if r < strategy[0] else 1
            child = KuhnState(state.cards)
            child.history = list(state.history) + [action_idx]
            child.current_player = 1 - p
            return self._cfr(child, traverser)

    def _get_strategies(self) -> dict[str, list[float]]:
        result = {}
        valid = [AbstractAction(0), AbstractAction(1)]
        for key, info_set in self.info_sets.items():
            result[key] = info_set.get_average_strategy(valid)
        return result
