"""Cards, the deck, and round scoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

FLIP_7_COUNT = 7
FLIP_7_BONUS = 15


class Kind(Enum):
    NUMBER = "number"
    PLUS = "plus"
    TIMES_TWO = "times_two"
    FREEZE = "freeze"
    FLIP_THREE = "flip_three"
    SECOND_CHANCE = "second_chance"


@dataclass(frozen=True)
class Card:
    kind: Kind
    value: int = 0  # meaningful for NUMBER and PLUS only

    def __str__(self) -> str:
        if self.kind is Kind.NUMBER:
            return str(self.value)
        if self.kind is Kind.PLUS:
            return f"+{self.value}"
        if self.kind is Kind.TIMES_TWO:
            return "x2"
        return self.kind.value.replace("_", " ").title()


def number(value: int) -> Card:
    return Card(Kind.NUMBER, value)


def plus(value: int) -> Card:
    return Card(Kind.PLUS, value)


TIMES_TWO = Card(Kind.TIMES_TWO)
FREEZE = Card(Kind.FREEZE)
FLIP_THREE = Card(Kind.FLIP_THREE)
SECOND_CHANCE = Card(Kind.SECOND_CHANCE)


def standard_deck() -> list[Card]:
    """The 94-card deck, unshuffled: n copies of each n from 1-12, and one 0."""
    deck = [number(0)]
    for n in range(1, 13):
        deck += [number(n)] * n
    deck += [plus(n) for n in (2, 4, 6, 8, 10)]
    deck.append(TIMES_TWO)
    deck += [FREEZE, FLIP_THREE, SECOND_CHANCE] * 3
    return deck


@dataclass
class Hand:
    """The cards in front of one player during a round."""

    numbers: list[Card] = field(default_factory=list)  # always unique values
    modifiers: list[Card] = field(default_factory=list)
    second_chance: Card | None = None
    freeze: Card | None = None  # a Freeze stays in front of the frozen player
    bust_card: Card | None = None  # the duplicate that busted the player

    def cards(self) -> list[Card]:
        singles = (self.second_chance, self.freeze, self.bust_card)
        return self.numbers + self.modifiers + [c for c in singles if c is not None]

    def has_number(self, value: int) -> bool:
        return any(card.value == value for card in self.numbers)

    def is_flip_7(self) -> bool:
        return len(self.numbers) >= FLIP_7_COUNT

    def score(self) -> int:
        """Numbers, then x2, then + modifiers, then the Flip 7 bonus. 0 if busted."""
        if self.bust_card is not None:
            return 0
        total = sum(card.value for card in self.numbers)
        if TIMES_TWO in self.modifiers:
            total *= 2
        total += sum(c.value for c in self.modifiers if c.kind is Kind.PLUS)
        if self.is_flip_7():
            total += FLIP_7_BONUS
        return total
