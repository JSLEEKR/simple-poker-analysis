"""Deck, Card, and Suit definitions for a standard 52-card poker deck.

All dataclasses are frozen (immutable).
Shuffle uses Fisher-Yates algorithm.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from enum import Enum
from typing import List

# Rank display mapping: 2-9 as digits, 10=T, 11=J, 12=Q, 13=K, 14=A
_RANK_STR = {
    2: "2", 3: "3", 4: "4", 5: "5", 6: "6", 7: "7", 8: "8", 9: "9",
    10: "T", 11: "J", 12: "Q", 13: "K", 14: "A",
}

_STR_RANK = {v: k for k, v in _RANK_STR.items()}


class Suit(str, Enum):
    """Card suits."""

    SPADES = "s"
    HEARTS = "h"
    DIAMONDS = "d"
    CLUBS = "c"


@dataclass(frozen=True, order=True)
class Card:
    """A single playing card.

    Attributes:
        rank: Integer 2-14 where Ace=14, King=13, Queen=12, Jack=11, Ten=10.
        suit: One of the four Suit values.
    """

    rank: int
    suit: Suit

    def __post_init__(self) -> None:
        if self.rank < 2 or self.rank > 14:
            raise ValueError(f"Rank must be 2-14, got {self.rank}")

    def __str__(self) -> str:
        return f"{_RANK_STR[self.rank]}{self.suit.value}"

    def __repr__(self) -> str:
        return f"Card({self!s})"

    @staticmethod
    def from_str(s: str) -> Card:
        """Parse a card from a 2-character string like 'As', 'Td', '2c'."""
        if len(s) != 2:
            raise ValueError(f"Card string must be 2 chars, got '{s}'")
        rank_char = s[0]
        suit_char = s[1]
        if rank_char not in _STR_RANK:
            raise ValueError(f"Unknown rank character: '{rank_char}'")
        rank = _STR_RANK[rank_char]
        suit = Suit(suit_char)
        return Card(rank=rank, suit=suit)


def _build_full_deck() -> list[Card]:
    """Build an ordered 52-card deck."""
    return [Card(rank=r, suit=s) for s in Suit for r in range(2, 15)]


class Deck:
    """A standard 52-card deck with Fisher-Yates shuffle.

    Usage:
        deck = Deck()
        deck.shuffle()
        hole = deck.deal(2)
    """

    def __init__(self) -> None:
        self._cards: list[Card] = _build_full_deck()
        self._index: int = 0

    def shuffle(self) -> None:
        """Shuffle using Python's C-implemented random.shuffle."""
        cards = list(self._cards)
        random.shuffle(cards)
        self._cards = cards
        self._index = 0

    def deal(self, n: int) -> list[Card]:
        """Deal n cards from the top of the deck.

        Raises:
            ValueError: If not enough cards remain.
        """
        if n < 0:
            raise ValueError(f"Cannot deal negative cards: {n}")
        if self._index + n > len(self._cards):
            raise ValueError(
                f"Not enough cards: requested {n}, remaining {self.remaining()}"
            )
        dealt = self._cards[self._index : self._index + n]
        self._index += n
        return dealt

    def remaining(self) -> int:
        """Number of cards remaining in the deck."""
        return len(self._cards) - self._index
