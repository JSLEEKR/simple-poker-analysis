"""Poker action types and player state definitions.

All dataclasses are frozen (immutable) to prevent accidental mutation.
All monetary amounts are int — no floats anywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.core.engine.deck import Card


class ActionType(str, Enum):
    """Legal player actions in No-Limit Texas Hold'em."""

    FOLD = "fold"
    CHECK = "check"
    CALL = "call"
    RAISE = "raise"
    ALLIN = "allin"


@dataclass(frozen=True)
class Action:
    """A single player action.

    Attributes:
        type: The action category.
        amount: Total bet amount for raise/allin; 0 for fold/check/call
                (call amount is computed by the engine).
    """

    type: ActionType
    amount: int = 0


@dataclass(frozen=True)
class PlayerState:
    """Snapshot of a single player at a poker table.

    Attributes:
        seat: Fixed seat number 1-9 for the tournament lifetime.
        name: Display name (human username or bot label).
        stack: Current chip count (int, never float).
        hole_cards: (Card, Card) when dealt, () when not yet dealt or hidden.
        is_active: False if the player has folded this hand or is eliminated.
        is_allin: True if the player is all-in this hand.
        current_bet: Amount bet in the current street.
        position: Positional label (BTN/SB/BB/UTG/UTG+1/UTG+2/MP/HJ/CO).
        is_eliminated: True if stack == 0 and player is out of the tournament.
    """

    seat: int
    name: str
    stack: int
    hole_cards: tuple  # tuple[Card, Card] | ()
    is_active: bool
    is_allin: bool
    current_bet: int
    position: str
    is_eliminated: bool = False
