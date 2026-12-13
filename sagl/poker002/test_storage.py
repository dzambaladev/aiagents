import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from poker002.gateway import GatewayError, encode
from poker002.storage import StorageError, StoredTable
from poker002.test_gateway import response


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "table.db"

    def create(self, path=None):
        return StoredTable.create(path or self.path, "persist", (("a", 25), ("b", 25), None))

    def start(self, s):
        return s.start("deal", seed=23, salt=bytes(range(32)))

    def move(self, s, seat, participant, move):
        b = s.bind(seat, participant)
        return s.respond(b, encode(response(json.loads(s.request(b)), move)))

    def test_unfinished_restore_matches_uninterrupted_and_no_duplicate_payout(self):
        with self.create() as left, self.create(self.path.with_name("ref.db")) as ref:
            a, b = self.start(left), self.start(ref)
            self.assertEqual(a, b)
            self.assertEqual(self.move(left, 0, "a", "call"), self.move(ref, 0, "a", "call"))
            left_view = left.request(left.bind(1, "b"))
            left_chain = left.trusted_fingerprint
            ref_binding = ref.bind(1, "b")
            reply = encode(response(json.loads(ref.request(ref_binding)), "fold"))
            expected = ref.respond(ref_binding, reply)
            expected_payout = ref.settle("pay", a["hand_id"])
            expected_hash = ref.trusted_fingerprint
        with StoredTable.open(self.path) as right:
            self.assertEqual(right.trusted_fingerprint, left_chain)
            binding = right.bind(1, "b")
            self.assertEqual(right.request(binding), left_view)
            self.assertEqual(right.respond(binding, reply), expected)
            self.assertEqual(right.settle("pay", a["hand_id"]), expected_payout)
            self.assertEqual(right.trusted_fingerprint, expected_hash)
            ledger = right.trusted_table.ledger
        with StoredTable.open(self.path) as again:
            seq = again.trusted_sequence
            self.assertIsNone(again.trusted_table.hand)
            self.assertEqual(again.respond(binding, reply), expected)
            self.assertEqual(again.settle("pay", a["hand_id"]), expected_payout)
            with self.assertRaises(ValueError):
                again.settle("second-pay", a["hand_id"])
            self.assertEqual(again.trusted_sequence, seq)
            self.assertEqual(again.trusted_table.ledger, ledger)
            self.assertEqual(again.trusted_fingerprint, expected_hash)

    def test_actual_process_exit_before_commit_and_after_commit(self):
        with self.create() as s:
            start = self.start(s)
            b = s.bind(0, "a")
            req = s.request(b)
            msg = encode(response(json.loads(req), "call"))
        program = """
import os,sys
from poker002.storage import StoredTable
before = sys.argv[3] == "before"
hook = (lambda kind: os._exit(71)) if before else None
s = StoredTable.open(sys.argv[1], before_commit=hook)
assert s.respond(s.bind(0, "a"), sys.argv[2])
os._exit(72)
"""
        for mode, code, count in (("before", 71, 1), ("after", 72, 2)):
            p = subprocess.run([sys.executable, "-c", program, str(self.path), msg, mode],
                               env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"},
                               capture_output=True, text=True, timeout=15)
            self.assertEqual(p.returncode, code, p.stderr)
            with StoredTable.open(self.path) as s:
                self.assertEqual(s.trusted_sequence, count)
                self.assertEqual(s.trusted_table._active().commitment, start["commitment"])
                self.assertEqual(len(s.trusted_table._active().trusted_events), count)
                if mode == "before":
                    self.assertEqual(s.request(b), req)
                else:
                    receipt = s.respond(b, msg)
                    self.assertEqual(json.loads(receipt)["first_event"], 1)
                    self.assertEqual(s.trusted_sequence, count)
                    self.assertEqual(s.trusted_table.hand.actor, 1)
                    with self.assertRaises(StorageError):
                        s.respond(b, encode(response(json.loads(req), "fold")))

    def test_rollback_during_start_hides_commitment_and_does_not_insert_deal(self):
        with self.create():
            pass
        def fail(kind):
            self.assertEqual(kind, "start")
            raise OSError("simulated commit interruption")
        with StoredTable.open(self.path, before_commit=fail) as s:
            with self.assertRaises(OSError):
                self.start(s)
            self.assertIsNone(s.trusted_table.hand)
            self.assertEqual(s.trusted_sequence, 0)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT count(*) FROM restricted_deals").fetchone(), (0,))
        with StoredTable.open(self.path) as s:
            self.start(s)
            s.request(s.bind(0, "a"))

    def test_separation_of_restricted_deal_and_agent_exports(self):
        with self.create() as s:
            start = self.start(s)
            b = s.bind(0, "a")
            before = s.request(b)
        with sqlite3.connect(self.path) as db:
            payload = db.execute("SELECT payload FROM events WHERE kind='start'").fetchone()[0]
            snap = db.execute("SELECT snapshot FROM head").fetchone()[0]
            deck, salt = db.execute("SELECT deck,salt FROM restricted_deals").fetchone()
        self.assertEqual(json.loads(payload), {"commitment": start["commitment"]})
        self.assertEqual(len(json.loads(deck)), 52)
        self.assertEqual(salt, bytes(range(32)).hex())
        for exported in (payload, snap, before):
            self.assertNotIn(salt, exported)
            self.assertNotIn(deck, exported)
        with StoredTable.open(self.path) as s:
            self.assertEqual(s.request(b), before)
            self.assertFalse(set(json.loads(before)["player"]["own_cards"]) &
                             set(map(str, s.trusted_table.hand.hole_cards(1))))

    def test_lifecycle_and_fallback_restore(self):
        with self.create() as s:
            s.join("join", 2, "c", 8)
            hand_id = self.start(s)["hand_id"]
            b = s.bind(0, "a")
            s.disconnect("link", b)
            actor = s.trusted_table.hand.actor
            current = s.bind(actor, s.trusted_table.seats[actor].participant)
            turn = json.loads(s.request(current))["turn_id"]
            self.assertEqual(json.loads(s.view(current))["public_actions"][-1]["source"],
                             "disconnect_fallback")
        with StoredTable.open(self.path) as s:
            self.assertFalse(s.trusted_table.seats[0].connected)
            out = s.fallback("late", current, turn)
            self.assertEqual(out, s.fallback("late", current, turn))
            s.settle("settled", hand_id)
            s.reconnect("up", 0, "a")
            paid = s.leave("leave", 2, "c")
            self.assertEqual(s.leave("leave", 2, "c"), paid)
            s.join("new", 2, "d", 10)
            s.rebuy("rebuy", 1, "b", 4)
            fp = s.trusted_fingerprint
        with StoredTable.open(self.path) as s:
            self.assertEqual(fp, s.trusted_fingerprint)
            self.assertEqual(s.trusted_table.seats[2].participant, "d")

    def test_corrupt_or_incompatible_state_rejected(self):
        edits = ("UPDATE head SET version=99", "UPDATE head SET snapshot='{}'",
                 "UPDATE restricted_deals SET salt='00000000000000000000000000000000'",
                 "UPDATE events SET result='null'", "UPDATE events SET kind='bogus'",
                 "UPDATE events SET op_id='changed'", "DELETE FROM events")
        for index, sql in enumerate(edits):
            with self.subTest(sql=sql):
                path = self.path.with_name(f"bad-{index}.db")
                with self.create(path) as s:
                    self.start(s)
                with sqlite3.connect(path) as db:
                    db.execute(sql)
                with self.assertRaises(StorageError):
                    StoredTable.open(path)
        self.path.write_bytes(b"not a database")
        with self.assertRaises(StorageError):
            StoredTable.open(self.path)

    def test_stale_local_writer_and_bad_response_do_not_mutate(self):
        with self.create() as first, StoredTable.open(self.path) as second:
            self.start(first)
            with self.assertRaises(StorageError):
                self.start(second)
            b = first.bind(0, "a")
            req = json.loads(first.request(b))
            with self.assertRaises(GatewayError):
                first.respond(b, encode(response(req, "check")))
            self.assertEqual(first.trusted_sequence, 1)
            self.assertEqual(req, json.loads(first.request(b)))
