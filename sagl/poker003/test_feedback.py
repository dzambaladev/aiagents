import json
from pathlib import Path
import tempfile
import unittest

from poker002.gateway import encode
from poker002.storage import StorageError, StoredTable
from poker003.feedback import Outbox, feedback_items


def act(table, move):
    t = table.trusted_table
    i = t.hand.actor
    binding = table.bind(i, t.seats[i].participant)
    req = json.loads(table.request(binding))
    keys = ("version", "session_id", "hand_id", "turn_id", "request_id")
    table.respond(binding, encode({k: req[k] for k in keys} | {"move": move}))


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "g.db"

    def complete_game(self):
        table = StoredTable.create(self.path, "fx", (("a", 25), ("b", 25), ("c", 25), ("d", 25)))
        table.start("start", seed=51)
        act(table, "fold")
        folded = table.trusted_table.hand.folded.index(True)
        while not table.trusted_table.hand.complete:
            h = table.trusted_table.hand
            act(table, "check" if "check" in h.legal_actions().moves else "call")
        return table, folded

    def test_showdown_privacy_payouts_and_own_cards(self):
        table, folded = self.complete_game()
        with table:
            hand = table.trusted_table.hand
            items = list(feedback_items(table.trusted_table))
            self.assertEqual(len(items), 4)
            self.assertEqual(hand.street.value, "showdown")
            others = set(range(4)) - {folded}
            for i, item in enumerate(items):
                self.assertEqual(set(item), {"version", "kind", "session_id", "hand_id",
                    "feedback_id", "recipient", "board", "showdown", "shown_cards",
                    "stacks_and_payouts", "own_result"})
                self.assertEqual({d["seat"] for d in item["shown_cards"]}, others)
                self.assertEqual(item["recipient"]["seat"], i)
                self.assertEqual(item["own_result"]["cards"], list(map(str, hand.hole_cards(i))))
                if i != folded:
                    cards = {c for record in item["shown_cards"] for c in record["cards"]}
                    self.assertFalse(cards & set(map(str, hand.hole_cards(folded))))
                self.assertEqual(sum(d["stack"] for d in item["stacks_and_payouts"]), 100)
                self.assertEqual(item["own_result"]["payout"], hand.settlement.payouts[i])

    def test_no_showdown_means_no_public_hole_cards(self):
        with StoredTable.create(self.path, "fx", (("a", 20), ("b", 20))) as t:
            t.start("deal", seed=1)
            act(t, "fold")
            for item in feedback_items(t.trusted_table):
                self.assertEqual(item["shown_cards"], [])
                self.assertFalse(item["showdown"])

    def test_lost_display_and_ack_after_reopening(self):
        table, _ = self.complete_game()
        with table, Outbox(self.path, "fx") as out:
            out.stage(table)
            self.assertIsNone(out.next_pending())
            settled_seq = table.trusted_sequence + 1
            self.assertEqual(out.recover(table), 1)
            first = out.next_pending()
        with StoredTable.open(self.path) as t, Outbox(self.path, "fx") as out:
            self.assertEqual(out.recover(t), 0)
            self.assertEqual(out.next_pending(), first)
            with self.assertRaises(StorageError):
                out.acknowledge(first | {"recipient": {"seat": 1, "participant": "b"}})
            out.acknowledge(first)
            out.acknowledge(first)
            self.assertNotEqual(out.next_pending()["feedback_id"], first["feedback_id"])
            self.assertEqual(t.trusted_sequence, settled_seq)

    def test_recover_after_game_commit_before_outbox_mark(self):
        table, _ = self.complete_game()
        with table, Outbox(self.path, "fx") as out:
            out.stage(table)
            h = table.trusted_table.hand_id
            table.settle(f"pay-{h}", h)
            seq, stacks = table.trusted_sequence, table.trusted_table.seats
        with StoredTable.open(self.path) as t, Outbox(self.path, "fx") as out:
            self.assertEqual(out.recover(t), 0)
            self.assertEqual(t.trusted_sequence, seq)
            self.assertEqual(t.trusted_table.seats, stacks)
            self.assertEqual(out.next_pending()["hand_id"], h)

    def test_recover_after_staging_before_payout(self):
        table, _ = self.complete_game()
        with table, Outbox(self.path, "fx") as out:
            out.stage(table)
            seq = table.trusted_sequence
        with StoredTable.open(self.path) as t, Outbox(self.path, "fx") as out:
            self.assertEqual(out.recover(t), 1)
            self.assertEqual(t.trusted_sequence, seq + 1)
            self.assertIsNone(t.trusted_table.hand)
            self.assertIsNotNone(out.next_pending())
