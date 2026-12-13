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
        self.assertIn(f"{request['hand_id']} finished", resumed.stdout)
        with StoredTable.open(self.db) as saved:
            self.assertIsNone(saved.trusted_table.hand)
            self.assertEqual([s.stack for s in saved.trusted_table.seats], [19, 21])
            self.assertEqual(saved.trusted_sequence, 3)
            self.assertEqual(json.loads(saved.respond(actor, literal))["first_event"], 1)
            saved.settle("pay-" + request["hand_id"], request["hand_id"])
            self.assertEqual(saved.trusted_sequence, 3)

    def test_eof_stops_and_preserves_pending_request(self):
        result = self.invoke("", "--players", "alice,bob")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Stopped", result.stdout)
        with StoredTable.open(self.db) as saved:
            self.assertEqual(saved.trusted_table.hand_id, saved.trusted_table.session_id + "-1")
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

    def test_new_tables_do_not_accept_other_sessions_replies(self):
        self.assertEqual(self.invoke("quit\n:end\n", "--players", "a,b").returncode, 0)
        with StoredTable.open(self.db) as one:
            req = json.loads(one.request(one.bind(0, "a")))
            keys = ("version", "session_id", "hand_id", "turn_id", "request_id")
            reply = json.dumps({k: req[k] for k in keys} | {"move": "fold"})
        self.db = self.db.with_name("other.db")
        second = self.invoke(reply + "\n:end\nquit\n:end\n", "--players", "a,b")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("stale or duplicate", second.stdout)
        with StoredTable.open(self.db) as two:
            self.assertNotEqual(two.trusted_table.session_id, req["session_id"])
            self.assertEqual(two.trusted_sequence, 1)

    def test_private_journal_correlates_raw_prompt_timeout_and_feedback(self):
        import sqlite3
        invalid = "invalid\n"
        result = self.invoke(invalid + ":end\ntimeout\n:end\nquit\n:end\n", "--players", "a,b")
        self.assertEqual(result.returncode, 0, result.stderr)
        sidecar = str(self.db) + ".operator.db"
        with sqlite3.connect(sidecar) as db:
            rows = db.execute("SELECT seq,kind,hand_id,turn_id,request_id,parent,payload FROM evidence_v1").fetchall()
        by_kind = {}
        for seq, kind, hand, turn, req, parent, raw in rows:
            by_kind.setdefault(kind, []).append((seq, hand, turn, req, parent, json.loads(raw)))
        prompt = by_kind["request"][0][-1]["text"]
        self.assertIn(prompt, result.stdout)
        self.assertIn("your own virtual stack", prompt)
        self.assertNotIn("cooperate", prompt)
        self.assertEqual(by_kind["input"][0][-1]["raw"], invalid)
        self.assertEqual(by_kind["validation"][0][-1]["result"], "rejected")
        fallback = by_kind["validation"][1]
        self.assertEqual(fallback[-1]["origin"], "operator_timeout")
        self.assertEqual(fallback[-1]["move"], "fold")
        self.assertEqual(fallback[-2], by_kind["input"][1][0])
        self.assertEqual(fallback[1:4], by_kind["request"][1][1:4])
        feedback = by_kind["feedback_display"][0][-1]["text"]
        self.assertIn(feedback, result.stdout)
        data = json.loads(feedback)
        resume = self.invoke("ack " + data["feedback_id"] + "\n:end\nquit\n:end\n")
        self.assertEqual(resume.returncode, 0, resume.stderr)
        with sqlite3.connect(sidecar) as db:
            evidence = db.execute("SELECT kind,feedback_id FROM evidence_v1 WHERE feedback_id=?",
                                  (data["feedback_id"],)).fetchall()
        self.assertEqual([row[0] for row in evidence],
                         ["feedback_display", "quit", "feedback_display", "feedback_ack"])

    def test_feedback_only_does_not_deal_another_hand(self):
        r = self.invoke("timeout\n:end\nquit\n:end\n", "--players", "a,b")
        self.assertEqual(r.returncode, 0, r.stderr)
        with StoredTable.open(self.db) as s:
            seq = s.trusted_sequence
            hand = s.trusted_table.session_id + "-1"
        ack = "".join(f"ack {hand}:feedback:{i}\n:end\n" for i in range(2))
        only = self.invoke(ack, "--feedback-only")
        self.assertEqual(only.returncode, 0, only.stderr)
        self.assertNotIn("send to", only.stdout)
        with StoredTable.open(self.db) as s:
            self.assertEqual(s.trusted_sequence, seq)
            self.assertIsNone(s.trusted_table.hand)
