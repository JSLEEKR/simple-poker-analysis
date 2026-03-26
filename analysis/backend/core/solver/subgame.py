"""Subgame tree construction for real-time CFR solving.

Builds a compact heads-up decision tree from the current game state.
The tree covers the current street plus (optionally) the next street,
with a configurable depth limit.

Betting abstraction:
  fold, check, call, raise_half (0.5× pot), raise_pot (1× pot),
  raise_2x (2× pot), allin.
  Max 2 raises per street (bet + raise, or raise + re-raise).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Optional

from backend.core.engine.game_state import Street


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

class SubgameActionLabel(IntEnum):
    """Compact action labels used inside the subgame tree."""
    FOLD = 0
    CHECK = 1
    CALL = 2
    RAISE_HALF = 3
    RAISE_POT = 4
    RAISE_2X = 5
    ALLIN = 6

NUM_SUBGAME_ACTIONS = len(SubgameActionLabel)

_RAISE_FRACTIONS = {
    SubgameActionLabel.RAISE_HALF: 0.5,
    SubgameActionLabel.RAISE_POT: 1.0,
    SubgameActionLabel.RAISE_2X: 2.0,
}


@dataclass
class SubgameAction:
    """A single action edge in the subgame tree."""
    label: SubgameActionLabel
    amount: int  # total bet-to amount (0 for fold/check)


@dataclass
class SubgameNode:
    """A node in the subgame tree.

    Attributes:
        player: 0 = bot (hero), 1 = opponent.
        info_key: Information set key for this node.
        actions: Available actions at this node.
        children: Mapping from action index → child node.
        is_terminal: Hand is over (someone folded or showdown).
        terminal_value: Payoff for player 0 if terminal, relative to pot.
        is_chance: True for street-transition chance nodes.
        is_leaf: Depth-limit reached; value computed by equity evaluation.
        pot: Current pot size at this node.
        street: Current street at this node.
        street_raises: Number of raises so far on this street.
    """
    player: int
    info_key: str = ""
    actions: list[SubgameAction] = field(default_factory=list)
    children: dict[int, SubgameNode] = field(default_factory=dict)
    is_terminal: bool = False
    terminal_value: float = 0.0
    is_chance: bool = False
    is_leaf: bool = False
    pot: int = 0
    street: Street = Street.PREFLOP
    street_raises: int = 0


@dataclass
class SubgameConfig:
    """Configuration for subgame tree building."""
    depth_limit: int = 2            # max streets beyond current (0=current only)
    max_raises_per_street: int = 2
    raise_fractions: tuple[float, ...] = (0.5, 1.0, 2.0)
    include_allin: bool = True
    max_nodes: int = 5000           # hard cap on tree size to prevent memory explosion


# ---------------------------------------------------------------------------
# Street progression
# ---------------------------------------------------------------------------

_NEXT_STREET = {
    Street.PREFLOP: Street.FLOP,
    Street.FLOP: Street.TURN,
    Street.TURN: Street.RIVER,
    Street.RIVER: None,
}


# ---------------------------------------------------------------------------
# Tree builder
# ---------------------------------------------------------------------------

def build_subgame(
    bot_stack: int,
    opp_stack: int,
    pot: int,
    current_bet: int,
    bot_bet: int,
    opp_bet: int,
    current_street: Street,
    bot_is_ip: bool,
    config: SubgameConfig | None = None,
) -> SubgameNode:
    """Build a subgame tree from the current betting state.

    Constructs a heads-up tree with the bot as player 0 and opponent
    as player 1.  ``bot_is_ip`` controls whether bot acts last
    (in position) on each street.

    Args:
        bot_stack: Bot's remaining stack (excluding current bet).
        opp_stack: Opponent's remaining stack (excluding current bet).
        pot: Dead money in the pot (from previous streets).
        current_bet: Current highest bet on this street.
        bot_bet: Bot's current contribution this street.
        opp_bet: Opponent's current contribution this street.
        current_street: The street we are currently on.
        bot_is_ip: True if bot acts second (in position).
        config: Tree-building options.

    Returns:
        Root SubgameNode of the tree.
    """
    if config is None:
        config = SubgameConfig()

    ctx = _BuildContext(
        bot_stack=bot_stack,
        opp_stack=opp_stack,
        pot=pot,
        current_street=current_street,
        bot_is_ip=bot_is_ip,
        config=config,
        streets_added=0,
    )

    # Determine who acts next:
    # If someone already bet (unmatched bets), the other must respond.
    # Otherwise, OOP acts first on a new street.
    if opp_bet > bot_bet:
        first_player = 0  # bot must respond to opponent's bet
    elif bot_bet > opp_bet:
        first_player = 1  # opponent must respond to bot's bet
    elif bot_is_ip:
        first_player = 1  # opponent acts first (OOP)
    else:
        first_player = 0  # bot acts first (OOP)

    # If there are unmatched bets, prior actions have already occurred
    if opp_bet > bot_bet or bot_bet > opp_bet:
        initial_actions = 1  # at least one bet/raise happened
        initial_raises = 0   # the open-bet doesn't count toward raise cap
    else:
        initial_actions = 0
        initial_raises = 0

    return _build_node(
        ctx=ctx,
        player=first_player,
        street=current_street,
        pot=pot,
        p0_bet=bot_bet,
        p1_bet=opp_bet,
        p0_stack=bot_stack,
        p1_stack=opp_stack,
        street_raises=initial_raises,
        last_action=None,
        street_actions=initial_actions,
    )


@dataclass
class _BuildContext:
    bot_stack: int
    opp_stack: int
    pot: int
    current_street: Street
    bot_is_ip: bool
    config: SubgameConfig
    streets_added: int
    _node_count: int = 0


def _build_node(
    ctx: _BuildContext,
    player: int,
    street: Street,
    pot: int,
    p0_bet: int,
    p1_bet: int,
    p0_stack: int,
    p1_stack: int,
    street_raises: int,
    last_action: SubgameActionLabel | None,
    street_actions: int,
) -> SubgameNode:
    """Recursively build a subgame node."""
    ctx._node_count += 1

    # Hard cap: convert to leaf if tree is too large
    if ctx._node_count > ctx.config.max_nodes:
        leaf = SubgameNode(player=player, pot=pot, street=street, street_raises=street_raises)
        leaf.is_leaf = True
        return leaf

    node = SubgameNode(player=player, pot=pot, street=street, street_raises=street_raises)

    my_bet = p0_bet if player == 0 else p1_bet
    opp_bet_val = p1_bet if player == 0 else p0_bet
    my_stack = p0_stack if player == 0 else p1_stack
    opp_stack_val = p1_stack if player == 0 else p0_stack

    current_bet = max(p0_bet, p1_bet)
    to_call = current_bet - my_bet

    # --- Terminal: both players acted and bets are matched ---
    # Street is over when both players have had a chance to act and bets are equal
    both_acted = street_actions >= 2 and p0_bet == p1_bet
    # Special: check-check ends the street
    check_check = (
        street_actions >= 2
        and last_action == SubgameActionLabel.CHECK
        and p0_bet == 0
        and p1_bet == 0
    )
    call_ends = last_action == SubgameActionLabel.CALL and street_actions >= 2

    if both_acted or check_check or call_ends:
        # Street is complete → either advance or create leaf
        return _handle_street_end(
            ctx, street, pot, p0_bet, p1_bet, p0_stack, p1_stack,
        )

    # --- Build available actions ---
    actions: list[SubgameAction] = []

    # Fold (only if facing a bet)
    if to_call > 0:
        actions.append(SubgameAction(label=SubgameActionLabel.FOLD, amount=0))

    # Check (only if no bet to call)
    if to_call == 0:
        actions.append(SubgameAction(label=SubgameActionLabel.CHECK, amount=0))

    # Call
    if to_call > 0:
        call_amt = min(to_call, my_stack)
        actions.append(SubgameAction(label=SubgameActionLabel.CALL, amount=call_amt))

    # Raises (if under the raise cap and we have chips)
    if street_raises < ctx.config.max_raises_per_street and my_stack > to_call:
        total_pot = pot + p0_bet + p1_bet
        effective_pot = total_pot + to_call  # pot after calling

        for frac in ctx.config.raise_fractions:
            raise_size = int(effective_pot * frac)
            raise_to = current_bet + max(raise_size, 1)
            bet_needed = raise_to - my_bet

            if bet_needed <= 0 or bet_needed >= my_stack:
                continue  # skip invalid or all-in-equivalent

            label = _fraction_to_label(frac)
            if label is not None:
                actions.append(SubgameAction(label=label, amount=raise_to))

        # All-in
        if ctx.config.include_allin and my_stack > to_call:
            allin_to = my_bet + my_stack
            actions.append(SubgameAction(
                label=SubgameActionLabel.ALLIN, amount=allin_to,
            ))

    # No actions means something went wrong; make it a leaf
    if not actions:
        node.is_leaf = True
        return node

    node.actions = actions
    node.info_key = f"p{player}|{street.value}|r{street_raises}|a{street_actions}"

    # --- Build children ---
    for i, action in enumerate(actions):
        child = _apply_action_and_recurse(
            ctx, player, street, pot,
            p0_bet, p1_bet, p0_stack, p1_stack,
            street_raises, street_actions, action,
        )
        node.children[i] = child

    return node


def _apply_action_and_recurse(
    ctx: _BuildContext,
    player: int,
    street: Street,
    pot: int,
    p0_bet: int,
    p1_bet: int,
    p0_stack: int,
    p1_stack: int,
    street_raises: int,
    street_actions: int,
    action: SubgameAction,
) -> SubgameNode:
    """Apply an action and build the child node."""
    other = 1 - player

    new_p0_bet = p0_bet
    new_p1_bet = p1_bet
    new_p0_stack = p0_stack
    new_p1_stack = p1_stack
    new_raises = street_raises

    if action.label == SubgameActionLabel.FOLD:
        # Terminal: other player wins the pot + bets
        node = SubgameNode(
            player=other,
            is_terminal=True,
            pot=pot,
            street=street,
        )
        # Value for player 0
        if player == 0:
            # Bot folded → loses what's in pot + own bet
            node.terminal_value = -(pot + p0_bet + p1_bet) / 2
        else:
            # Opponent folded → bot wins
            node.terminal_value = (pot + p0_bet + p1_bet) / 2
        return node

    elif action.label == SubgameActionLabel.CHECK:
        pass  # no change to bets/stacks

    elif action.label == SubgameActionLabel.CALL:
        current_bet = max(p0_bet, p1_bet)
        if player == 0:
            cost = min(current_bet - p0_bet, p0_stack)
            new_p0_bet = p0_bet + cost
            new_p0_stack = p0_stack - cost
        else:
            cost = min(current_bet - p1_bet, p1_stack)
            new_p1_bet = p1_bet + cost
            new_p1_stack = p1_stack - cost

    elif action.label in (
        SubgameActionLabel.RAISE_HALF,
        SubgameActionLabel.RAISE_POT,
        SubgameActionLabel.RAISE_2X,
        SubgameActionLabel.ALLIN,
    ):
        raise_to = action.amount
        if player == 0:
            cost = raise_to - p0_bet
            cost = min(cost, p0_stack)
            new_p0_bet = p0_bet + cost
            new_p0_stack = p0_stack - cost
        else:
            cost = raise_to - p1_bet
            cost = min(cost, p1_stack)
            new_p1_bet = p1_bet + cost
            new_p1_stack = p1_stack - cost
        new_raises = street_raises + 1

    # Check if either player is all-in (no further actions possible)
    if new_p0_stack == 0 or new_p1_stack == 0:
        # All-in → both committed → resolve at showdown
        if action.label == SubgameActionLabel.CALL or (
            action.label != SubgameActionLabel.FOLD
            and new_p0_bet == new_p1_bet
        ):
            return _handle_street_end(
                ctx, street, pot, new_p0_bet, new_p1_bet,
                new_p0_stack, new_p1_stack,
            )
        # Opponent still needs to act (facing a raise/allin)
        if action.label != SubgameActionLabel.CALL:
            return _build_node(
                ctx, other, street, pot,
                new_p0_bet, new_p1_bet,
                new_p0_stack, new_p1_stack,
                new_raises, action.label, street_actions + 1,
            )

    return _build_node(
        ctx, other, street, pot,
        new_p0_bet, new_p1_bet,
        new_p0_stack, new_p1_stack,
        new_raises, action.label, street_actions + 1,
    )


def _handle_street_end(
    ctx: _BuildContext,
    street: Street,
    pot: int,
    p0_bet: int,
    p1_bet: int,
    p0_stack: int,
    p1_stack: int,
) -> SubgameNode:
    """Handle end of a street: advance to next street or create leaf."""
    new_pot = pot + p0_bet + p1_bet
    next_street = _NEXT_STREET.get(street)

    # Check depth limit
    streets_from_start = _street_distance(ctx.current_street, street)
    at_depth_limit = streets_from_start >= ctx.config.depth_limit

    # Either player all-in → leaf (run out remaining boards)
    both_allin = p0_stack == 0 or p1_stack == 0

    if next_street is None or at_depth_limit or both_allin:
        # Leaf node — value will be computed by the solver via equity
        node = SubgameNode(
            player=0,
            is_leaf=True,
            pot=new_pot,
            street=street if next_street is None else next_street or street,
        )
        return node

    # Advance to next street — OOP acts first
    if ctx.bot_is_ip:
        first_player = 1  # opponent is OOP
    else:
        first_player = 0  # bot is OOP

    return _build_node(
        ctx, first_player, next_street, new_pot,
        0, 0,  # bets reset
        p0_stack, p1_stack,
        0,  # raises reset
        None, 0,
    )


def _street_distance(start: Street, current: Street) -> int:
    """Number of streets between start and current."""
    order = [Street.PREFLOP, Street.FLOP, Street.TURN, Street.RIVER]
    try:
        return order.index(current) - order.index(start)
    except ValueError:
        return 0


def _fraction_to_label(frac: float) -> SubgameActionLabel | None:
    """Map a raise fraction to its SubgameActionLabel."""
    if abs(frac - 0.5) < 0.01:
        return SubgameActionLabel.RAISE_HALF
    if abs(frac - 1.0) < 0.01:
        return SubgameActionLabel.RAISE_POT
    if abs(frac - 2.0) < 0.01:
        return SubgameActionLabel.RAISE_2X
    return None


def count_nodes(root: SubgameNode) -> int:
    """Count total nodes in the tree (for diagnostics)."""
    count = 1
    for child in root.children.values():
        count += count_nodes(child)
    return count
