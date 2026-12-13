"""Card and hand primitives for the offline SAGL poker engine."""

from collections import Counter
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from itertools import combinations
from random import Random


class Suit(StrEnum):
    CLUBS = "c"
    DIAMONDS = "d"
    HEARTS = "h"
    SPADES = "s"


_RANKS = "23456789TJQKA"


@dataclass(frozen=True, slots=True)
class Card:
    """An immutable rank/suit pair with a canonical two-character encoding."""

    rank: int
    suit: Suit

    def __post_init__(self) -> None:
        if type(self.rank) is not int or not 2 <= self.rank <= 14:
            raise ValueError("rank must be an integer in 2..14")
        if not isinstance(self.suit, Suit):
            raise ValueError("suit must be a Suit")

    @classmethod
    def parse(cls, code: str) -> "Card":
        if not isinstance(code, str) or len(code) != 2 or code[0] not in _RANKS:
            raise ValueError("card must be encoded as two characters, e.g. As")
        return cls(_RANKS.index(code[0]) + 2, Suit(code[1]))

    def __str__(self) -> str:
        return _RANKS[self.rank - 2] + self.suit.value


def standard_deck() -> tuple[Card, ...]:
    """Canonical deck order: clubs, diamonds, hearts, spades; low to high."""
    return tuple(Card(rank, suit) for suit in Suit for rank in range(2, 15))


def shuffled_deck(seed: int) -> tuple[Card, ...]:
    """Replayable Fisher–Yates shuffle, independent of global RNG state.

    Uses only the seeded Random.random stream (the compatible stream across
    Python versions). Rejection avoids bias when drawing bounded integers.
    Seeds are for offline replay, not secret dealing with untrusted players.
    """
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    rng = Random(seed)
    deck = list(standard_deck())
    span = 1 << 53
    for i in range(len(deck) - 1, 0, -1):
        bound = i + 1
        limit = span - span % bound
        value = int(rng.random() * span)
        while value >= limit:
            value = int(rng.random() * span)
        j = value % bound
        deck[i], deck[j] = deck[j], deck[i]
    return tuple(deck)


class Category(IntEnum):
    HIGH_CARD = 0
    ONE_PAIR = 1
    TWO_PAIR = 2
    THREE_OF_A_KIND = 3
    STRAIGHT = 4
    FLUSH = 5
    FULL_HOUSE = 6
    FOUR_OF_A_KIND = 7
    STRAIGHT_FLUSH = 8


# Larger tuples win; equal tuples tie. Suits never break a tie.
HandScore = tuple[int, ...]


def _checked(cards, minimum: int, maximum: int) -> tuple[Card, ...]:
    hand = tuple(cards)
    if not minimum <= len(hand) <= maximum:
        raise ValueError(f"expected {minimum}..{maximum} cards")
    if any(not isinstance(card, Card) for card in hand):
        raise ValueError("hand must contain Card instances")
    if len(set(hand)) != len(hand):
        raise ValueError("duplicate card in hand")
    return hand


def _five(hand: tuple[Card, ...]) -> HandScore:
    ranks = sorted((card.rank for card in hand), reverse=True)
    counts = Counter(ranks)
    groups = sorted(((n, r) for r, n in counts.items()), reverse=True)
    shape = tuple(n for n, _ in groups)
    group_ranks = tuple(r for _, r in groups)
    flush = all(card.suit == hand[0].suit for card in hand)
    straight = 0
    if len(counts) == 5:
        if ranks[0] - ranks[-1] == 4:
            straight = ranks[0]
        elif ranks == [14, 5, 4, 3, 2]:
            straight = 5
    if flush and straight:
        return (Category.STRAIGHT_FLUSH, straight)
    if shape == (4, 1):
        return (Category.FOUR_OF_A_KIND, *group_ranks)
    if shape == (3, 2):
        return (Category.FULL_HOUSE, *group_ranks)
    if flush:
        return (Category.FLUSH, *ranks)
    if straight:
        return (Category.STRAIGHT, straight)
    if shape == (3, 1, 1):
        return (Category.THREE_OF_A_KIND, *group_ranks)
    if shape == (2, 2, 1):
        return (Category.TWO_PAIR, *group_ranks)
    if shape == (2, 1, 1, 1):
        return (Category.ONE_PAIR, *group_ranks)
    return (Category.HIGH_CARD, *ranks)


def evaluate_five(cards) -> HandScore:
    return _five(_checked(cards, 5, 5))


def evaluate(cards) -> HandScore:
    """Score the best five of five to seven distinct cards (seven at showdown)."""
    hand = _checked(cards, 5, 7)
    if len(hand) == 5:
        return _five(hand)
    return max(_five(candidate) for candidate in combinations(hand, 5))
