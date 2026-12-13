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
        first = self.invoke("quit\n", "--players", "alice,bob", "--stack", "20")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("send to alice", first.stdout)
        with StoredTable.open(self.db) as saved:
            self.assertEqual(saved.trusted_sequence, 1)
            actor = saved.bind(0, "alice")
            request = json.loads(saved.request(actor))
        keys = ("version", "session_id", "hand_id", "turn_id", "request_id")
        literal = json.dumps({k: request[k] for k in keys} | {"move": "fold"})
        resumed = self.invoke(literal + "\n")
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
