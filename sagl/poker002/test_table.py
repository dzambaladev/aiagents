import json
import unittest

from poker001.core import Card, standard_deck
from poker002.table import Table, TableError


def move(table, move, rid, **extra):
    actor = table.hand.actor
    return table.submit(actor, json.dumps({
        "version": 1, "request_id": rid, "turn_id": table._active().turn_id,
        "move": move, **extra,
    }))


def arrange(*cards):
    front = tuple(map(Card.parse, cards))
    return front + tuple(card for card in standard_deck() if card not in front)


class TableTests(unittest.TestCase):
    def test_consecutive_hands_pay_once_and_rotate(self):
        t = Table("seq", (("ann", 20), ("bob", 20), ("cam", 20)), first_button=1)
        seen = set()
        for n, button in enumerate((1, 2, 0, 1), 1):
            before = tuple(s.stack for s in t.seats)
            hand_id = t.start(seed=n)
            self.assertEqual(hand_id, f"seq-{n}")
            self.assertNotIn(hand_id, seen)
            seen.add(hand_id)
            self.assertEqual(t.hand.button, button)
            self.assertEqual(t.hand.initial_total, sum(before))
            while not t.hand.complete:
                move(t, "fold", str(len(t._active().trusted_events)))
            expected = t.hand.stacks
            self.assertEqual(t.seats[0].stack, before[0])
            t.settle(hand_id)
            self.assertEqual(tuple(s.stack for s in t.seats), expected)
            with self.assertRaises(TableError):
                t.settle(hand_id)
        self.assertEqual(sum(e.chips for e in t.ledger), 60)

    def test_bust_into_heads_up_then_stop(self):
        t = Table("bust", (("ann", 8), ("bob", 1), ("cam", 8)))
        first = t.start(deck=arrange("2c", "As", "3c", "4d", "Ah", "5d", "6s", "Ac",
                                     "Ad", "7d", "8s", "9h", "Ts", "Jd"))
        move(t, "fold", "f")
        self.assertTrue(t.hand.complete)
        t.settle(first)
        self.assertEqual(t.seats[1].stack, 0)
        self.assertEqual(t.seats[1].participant, "bob")
        second = t.start(deck=arrange("2c", "As", "4d", "Ah", "6s", "Ac",
                                      "Ad", "7d", "8s", "9h", "Ts", "Jd"))
        self.assertEqual((t.hand.button, t.hand.sb_seat, t.hand.bb_seat), (2, 2, 0))
        move(t, "all-in", "a")
        move(t, "call", "c")
        t.settle(second)
        self.assertFalse(t.can_start)
        with self.assertRaises(TableError):
            t.start()
        self.assertEqual(sum(s.stack for s in t.seats), 17)

    def test_reject_invalid_transitions_and_inputs(self):
        with self.assertRaises(TableError):
            Table("bad", (("x", 1), ("x", 2)))
        with self.assertRaises(TableError):
            Table("bad", (("x", True), None))
        with self.assertRaises(TableError):
            Table("bad", (None, None), big_blind=0)
        t = Table("valid", (None, ("x", 7), ("y", 7)))
        with self.assertRaises(TableError):
            t.submit(0, "{}")
        with self.assertRaises(TableError):
            t.settle(None)
        with self.assertRaises(ValueError):
            t.start(deck=())
        self.assertIsNone(t.hand_id)
        self.assertEqual(t.start(seed=2), "valid-1")
        self.assertEqual(t.hand.button, 1)
        for wrong in (t.hand_id, "valid-0"):
            with self.assertRaises(TableError):
                t.settle(wrong)
        with self.assertRaises(TableError):
            t.start(seed=3)
        t.assert_invariants()
