import json
import unittest

from poker001.protocol import ProtocolError
from poker002.table import Table, TableError
from poker002.test_table import arrange, move


def finish(t):
    while not t.hand.complete:
        move(t, "fold", f"f{len(t._active().trusted_events)}")
    return t.settle(t.hand_id)


class LifecycleTests(unittest.TestCase):
    def test_join_leave_rejoin_and_rebuy_accounting(self):
        t = Table("life", (("a", 20), None, ("c", 20)))
        for seat, participant, chips in ((0, "b", 21), (1, "c", 9), (1, "b", False)):
            with self.assertRaises(TableError):
                t.join(seat, participant, chips)
        t.join(1, "b", 9)
        first = t.start(seed=1)
        for fn, args in ((t.join, (1, "b", 6)), (t.leave, (1, "b")),
                         (t.rebuy, (1, "b", 6)), (t.reconnect, (1, "b"))):
            with self.assertRaises(TableError):
                fn(*args)
        finish(t)
        with self.assertRaises(TableError):
            t.leave(1, "c")
        cash = t.leave(1, "b")
        t.join(1, "other", 11)
        with self.assertRaises(TableError):
            t.rebuy(1, "b", 3)
        cash_other = t.leave(1, "other")
        self.assertEqual(cash_other, 11)
        t.join(1, "b", 7)
        t.rebuy(1, "b", 3)
        self.assertEqual(t.seats[1].stack, 10)
        self.assertEqual([e.kind for e in t.ledger],
                         ["buy_in", "buy_in", "buy_in", "cash_out", "buy_in",
                          "cash_out", "buy_in", "rebuy"])
        self.assertEqual(sum(e.chips for e in t.ledger), 59 - cash)
        self.assertNotEqual(t.start(seed=2), first)

    def test_disconnect_reserves_stack_and_reconnects_between_hands(self):
        t = Table("life", (("a", 20), ("b", 20), ("c", 20)))
        h = t.start(seed=2)
        first_actor = t.hand.actor
        who = t.seats[first_actor].participant
        receipt = t.disconnect(first_actor, who, h, "link")
        self.assertEqual(t.disconnect(first_actor, who, h, "link"), receipt)
        self.assertFalse(t.seats[first_actor].connected)
        events = t._active().trusted_events
        self.assertEqual([e.kind for e in events[-2:]], ["disconnect", "disconnect_fallback"])
        self.assertEqual(json.loads(events[-1].details_json)["move"], "fold")
        with self.assertRaises(TableError):
            t.reconnect(first_actor, who)
        finish(t)
        parked = t.seats[first_actor].stack
        self.assertGreater(parked, 0)
        t.start(seed=3)
        self.assertFalse(t.hand.seated[first_actor])
        self.assertEqual(t.hand.initial_total, 60 - parked)
        with self.assertRaises(TableError):
            t.disconnect(first_actor, who, h, "link")
        finish(t)
        self.assertEqual(t.seats[first_actor].stack, parked)
        t.reconnect(first_actor, who)
        with self.assertRaises(TableError):
            t.reconnect(first_actor, who)
        t.start(seed=4)
        self.assertTrue(t.hand.seated[first_actor])
        self.assertEqual(t.hand.initial_total, 60)

    def test_timeout_is_distinct_and_stale_requests_are_rejected(self):
        t = Table("life", (("a", 10), ("b", 10), ("c", 10)))
        h = t.start(seed=4)
        seat = t.hand.actor
        who = t.seats[seat].participant
        turn = t._active().turn_id
        receipt = t.timeout(seat, who, h, turn, "late")
        self.assertEqual(t.timeout(seat, who, h, turn, "late"), receipt)
        self.assertTrue(t.seats[seat].connected)
        self.assertEqual(t._active().trusted_events[-1].kind, "timeout")
        with self.assertRaises(ProtocolError):
            t.timeout(seat, who, h, turn, "another")
        with self.assertRaises(TableError):
            t.timeout(seat, "someone", h, turn, "different")
        finish(t)
        t.start(seed=5)
        with self.assertRaises(TableError):
            t.timeout(seat, who, h, turn, "late")

    def test_zero_stack_rebuy_and_cashout_of_parked_seat(self):
        t = Table("life", (("a", 1), ("b", 4)))
        t.start(deck=arrange("As", "2c", "Ah", "4d", "6s", "Ac", "Ad",
                             "7d", "8s", "9h", "Ts", "Jd"))
        finish(t)
        self.assertEqual(t.seats[0].stack, 0)
        self.assertFalse(t.can_start)
        t.rebuy(0, "a", 2)
        self.assertTrue(t.can_start)
        removed = t.leave(0, "a")
        self.assertFalse(t.can_start)
        t.join(0, "new", 1)
        t.rebuy(0, "new", 3)
        t.rebuy(1, "b", 1)
        self.assertTrue(t.can_start)
        self.assertEqual(sum(e.chips for e in t.ledger), 12 - removed)
        h = t.start(seed=9)
        seat = t.hand.actor
        who = t.seats[seat].participant
        t.disconnect(seat, who, h, "d")
        finish(t)
        before = t.seats[seat].stack
        self.assertEqual(t.leave(seat, who), before)
        self.assertEqual(t.ledger[-1].chips, -before)

    def test_out_of_turn_disconnect_waits_and_checks_if_legal(self):
        t = Table("life", (("a", 20), ("b", 20)))
        h = t.start(seed=11)
        t.disconnect(1, "b", h, "down")
        self.assertEqual(t.hand.actor, 0)
        self.assertEqual(t._active().trusted_events[-1].kind, "disconnect")
        move(t, "call", "call")
        e = t._active().trusted_events[-1]
        self.assertEqual(e.kind, "disconnect_fallback")
        self.assertEqual(json.loads(e.details_json)["move"], "check")
        finish(t)
        self.assertFalse(t.can_start)
