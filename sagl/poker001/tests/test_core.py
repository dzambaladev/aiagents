import unittest
from dataclasses import FrozenInstanceError

from poker001.core import Card, Category, Suit, evaluate, evaluate_five, shuffled_deck, standard_deck


def cards(line):
    return tuple(Card.parse(code) for code in line.split())


def score(line):
    return evaluate(cards(line))


class CardTests(unittest.TestCase):
    def test_immutable_and_canonical(self):
        card = Card.parse("As")
        self.assertEqual(card, Card(14, Suit.SPADES))
        self.assertEqual(str(card), "As")
        with self.assertRaises(FrozenInstanceError):
            card.rank = 2

    def test_malformed_card(self):
        for code in ("1s", "Asx", "AX", "10s", "", None):
            with self.subTest(code=code), self.assertRaises(ValueError):
                Card.parse(code)
        for rank in (1, 15, True, 2.0):
            with self.subTest(rank=rank), self.assertRaises(ValueError):
                Card(rank, Suit.CLUBS)
        with self.assertRaises(ValueError):
            Card(2, "c")

    def test_deck_size_uniqueness_and_roundtrip(self):
        deck = standard_deck()
        self.assertEqual(len(deck), 52)
        self.assertEqual(len(set(deck)), 52)
        self.assertEqual(tuple(map(Card.parse, map(str, deck))), deck)
        self.assertEqual((str(deck[0]), str(deck[-1])), ("2c", "As"))

    def test_seeded_shuffle_is_a_replayable_permutation(self):
        base = set(standard_deck())
        for seed in (0, 1, -100, 123456789):
            with self.subTest(seed=seed):
                a = shuffled_deck(seed)
                self.assertEqual(a, shuffled_deck(seed))
                self.assertEqual((len(a), set(a)), (52, base))
        self.assertNotEqual(shuffled_deck(1), shuffled_deck(2))
        with self.assertRaises(ValueError):
            shuffled_deck(True)


class EvaluationTests(unittest.TestCase):
    def test_all_nine_categories(self):
        examples = [
            ("As Kd 9c 7s 3d", Category.HIGH_CARD),
            ("As Ad 9c 7s 3d", Category.ONE_PAIR),
            ("As Ad 9c 9s 3d", Category.TWO_PAIR),
            ("As Ad Ac 7s 3d", Category.THREE_OF_A_KIND),
            ("9s Td Jc Qs Kd", Category.STRAIGHT),
            ("As Ks 9s 7s 3s", Category.FLUSH),
            ("As Ad Ac 7s 7d", Category.FULL_HOUSE),
            ("As Ad Ac Ah 3d", Category.FOUR_OF_A_KIND),
            ("9s Ts Js Qs Ks", Category.STRAIGHT_FLUSH),
        ]
        ranks = []
        for line, category in examples:
            with self.subTest(category=category):
                result = evaluate_five(cards(line))
                self.assertEqual(result[0], category)
                ranks.append(result)
        self.assertEqual(ranks, sorted(ranks))

    def test_straight_and_straight_flush_wheels(self):
        self.assertEqual(score("As 2d 3c 4s 5d"), (Category.STRAIGHT, 5))
        self.assertEqual(score("As 2s 3s 4s 5s"), (Category.STRAIGHT_FLUSH, 5))
        self.assertGreater(score("2s 3d 4c 5s 6d"), score("As 2d 3c 4s 5d"))
        self.assertEqual(score("As Ks Qs Js Ts"), (Category.STRAIGHT_FLUSH, 14))

    def test_kickers_and_rank_priorities(self):
        examples = [
            ("As Kd 9c 7s 4d", "As Kd 9c 7s 3d"),
            ("As Ad Kc Js 4d", "As Ad Kc Js 3d"),
            ("As Ad 9c 9s Kd", "As Ad 9c 9s Qd"),
            ("As Ad Ac Ks 4d", "As Ad Ac Ks 3d"),
            ("As Ks 9s 7s 4s", "As Ks 9s 7s 3s"),
            ("As Ad Ac 8s 8d", "As Ad Ac 7s 7d"),
            ("As Ad Ac Ah Kd", "As Ad Ac Ah Qd"),
            ("Ks Kd Kc 2s 2d", "Qs Qd Qc As Ad"),
        ]
        for high, low in examples:
            with self.subTest(high=high, low=low):
                self.assertGreater(score(high), score(low))

    def test_best_five_of_seven_including_higher_trip(self):
        self.assertEqual(score("As Ad Ac Ks Kd Kc 2h"), (Category.FULL_HOUSE, 14, 13))
        self.assertEqual(score("As 2d 3c 4s 5d 6h Kh"), (Category.STRAIGHT, 6))
        self.assertEqual(score("As Ks Js 8s 6s 3s 2h"), (Category.FLUSH, 14, 13, 11, 8, 6))

    def test_suits_do_not_break_board_tie(self):
        first = cards("Ah Kd Qc Js Th 2c 3c")
        second = cards("Ah Kd Qc Js Th 4c 5c")
        self.assertEqual(evaluate(first), evaluate(second))
        self.assertEqual(evaluate(first), evaluate(reversed(first)))

    def test_invalid_hand_rejected(self):
        for line in ("As Kd Qc Js", "As Kd Qc Js Th 2c 3c 4c", "As As Qc Js Th"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                score(line)
        with self.assertRaises(ValueError):
            evaluate_five(cards("As Kd Qc Js Th 2c"))


if __name__ == "__main__":
    unittest.main()
