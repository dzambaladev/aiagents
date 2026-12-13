import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from poker002.storage import StoredTable


class ManualCliTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "table.db"

    def invoke(self, text, *args):
        return subprocess.run(
            [sys.executable, "play_live.py", "--db", str(self.db), "--hands", "1", *args],
            input=text, text=True, capture_output=True, timeout=10,
            cwd=Path(__file__).resolve().parents[1],
            env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"},
        )

    def test_manual_exchange_quit_resume_and_once_only_settlement(self):
        first = self.invoke("quit\n:end\n", "--players", "alice,bob", "--stack", "20")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("send to alice", first.stdout)
        with StoredTable.open(self.db) as saved:
            self.assertEqual(saved.trusted_sequence, 1)
            actor = saved.bind(0, "alice")
            request = json.loads(saved.request(actor))
        keys = ("version", "session_id", "hand_id", "turn_id", "request_id")
        literal = json.dumps({k: request[k] for k in keys} | {"move": "fold"})
        resumed = self.invoke(literal + "\n:end\n")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertIn("live-1 finished", resumed.stdout)
        with StoredTable.open(self.db) as saved:
            self.assertIsNone(saved.trusted_table.hand)
            self.assertEqual([s.stack for s in saved.trusted_table.seats], [19, 21])
            self.assertEqual(saved.trusted_sequence, 3)
            self.assertEqual(json.loads(saved.respond(actor, literal))["first_event"], 1)
            saved.settle("pay-live-1", "live-1")
            self.assertEqual(saved.trusted_sequence, 3)

    def test_eof_stops_and_preserves_pending_request(self):
        result = self.invoke("", "--players", "alice,bob")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Stopped", result.stdout)
        with StoredTable.open(self.db) as saved:
            self.assertEqual(saved.trusted_table.hand_id, "live-1")
            self.assertEqual(saved.trusted_sequence, 1)

    def test_fenced_reply_does_not_leave_tail_for_next_turn(self):
        launch = self.invoke("quit\n:end\n", "--players", "a,b")
        self.assertEqual(launch.returncode, 0, launch.stderr)
        with StoredTable.open(self.db) as saved:
            req = json.loads(saved.request(saved.bind(0, "a")))
            keys = ("version", "session_id", "hand_id", "turn_id", "request_id")
            reply = json.dumps({k: req[k] for k in keys} | {"move": "call"}, indent=2)
        framed = "Here it is:\n```json\n" + reply + "\n```\nThanks.\n:end\n"
        result = self.invoke(framed + framed + "timeout\n:end\nquit\n:end\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("REJECTED"), 1)
        self.assertIn("stale or duplicate", result.stdout)
        with StoredTable.open(self.db) as saved:
            self.assertEqual(saved.trusted_sequence, 3)
            self.assertEqual([e.kind for e in saved.trusted_table._active().trusted_events],
                             ["start", "action", "timeout"])

    def test_reject_then_eof_does_not_move_and_roster_cannot_be_overridden(self):
        first = self.invoke('{"wrong": 5}\n:end\ntimeout\n', "--players", "a,b")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("REJECTED", first.stdout)
        self.assertIn("Stopped", first.stdout)
        for args in (("--players", "a,z"), ("--stack", "30")):
            result = self.invoke("", *args)
            self.assertEqual(result.returncode, 2)
            self.assertIn("only apply when creating", result.stderr)
        with StoredTable.open(self.db) as saved:
            self.assertEqual(saved.trusted_sequence, 1)
            self.assertEqual(saved.trusted_table.hand.actor, 0)
