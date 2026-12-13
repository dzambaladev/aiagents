import json
import os
from pathlib import Path
import tempfile
import unittest

from poker002.gateway import encode
from poker002.storage import StoredTable
from poker003.evidence import Evidence, private_game_path
from poker003.feedback import Outbox
from poker003.input import Frame


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "game.db"

    def fixture(self, game, evidence, *, move="call"):
        b = game.bind(0, "a")
        req = json.loads(game.request(b))
        context = {k: req[k] for k in ("hand_id", "turn_id", "request_id")}
        context.update(seat=0, participant="a")
        request_id = evidence.record("request", context, {"text": game.request(b)})
        message = encode({k: req[k] for k in ("version", "session_id", "hand_id", "turn_id",
                                             "request_id")} | {"move": move})
        return b, context, request_id, message

    def test_recover_at_each_side_of_commit_without_duplicate(self):
        for directly_committed in (False, True):
            with self.subTest(directly_committed=directly_committed):
                path = self.path.with_name(f"game-{directly_committed}.db")
                with StoredTable.create(path, "ev", (("a", 10), ("b", 10))) as game, Outbox(path, "ev") as out:
                    game.start("start", seed=7)
                    journal = Evidence(out)
                    binding, context, displayed, message = self.fixture(game, journal)
                    raw = "```json\n" + message + "\n```\n"
                    attempted = journal.prepare(context, Frame("paste", raw), message, 1, displayed)
                    if directly_committed:
                        game.respond(binding, message)
                with StoredTable.open(path) as game, Outbox(path, "ev") as out:
                    journal = Evidence(out)
                    result = journal.recover(game)
                    self.assertEqual(result["move"], "call")
                    self.assertEqual(result["origin"], "participant_reply")
                    self.assertEqual(game.trusted_sequence, 2)
                    self.assertIsNone(journal.recover(game))
                    rows = out.db.execute("""SELECT kind,parent,session_id,hand_id,turn_id,request_id,at_utc,payload
                                           FROM evidence_v1 ORDER BY seq""").fetchall()
                    self.assertEqual([r[0] for r in rows], ["request", "input", "validation"])
                    self.assertEqual([r[1] for r in rows], [None, displayed, attempted])
                    for row in rows:
                        self.assertEqual(row[2:6], ("ev", *(context[k] for k in ("hand_id","turn_id","request_id"))))
                        self.assertTrue(row[6].endswith("+00:00"))
                    self.assertEqual(json.loads(rows[1][-1])["raw"], raw)

    def test_rejected_raw_paste_does_not_advance_game(self):
        with StoredTable.create(self.path, "ev", (("a", 10), ("b", 10))) as game, Outbox(self.path, "ev") as out:
            game.start("start", seed=7)
            journal = Evidence(out)
            _, context, sent, message = self.fixture(game, journal, move="check")
            journal.reject(context, Frame("paste", "bad\n"), "malformed", 1, sent)
            self.assertIsNone(journal.recover(game))
            journal.prepare(context, Frame("paste", message), message, 1, sent)
            self.assertEqual(journal.recover(game)["result"], "rejected")
            self.assertEqual(game.trusted_sequence, 1)
            self.assertEqual(game.trusted_table.hand.actor, 0)
            self.assertEqual(out.db.execute("SELECT count(*) FROM evidence_v1 WHERE kind='validation'").fetchone(), (2,))

    @unittest.skipUnless(os.name == "posix", "POSIX mode checks")
    def test_rejects_git_tree_shared_mode_and_symlink(self):
        with self.assertRaisesRegex(ValueError, "outside Git"):
            private_game_path(Path(__file__).resolve().parent / "game.db")
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.path.touch(mode=0o600)
        self.path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "0600"):
            private_game_path(self.path)
        self.path.chmod(0o600)
        self.assertEqual(private_game_path(self.path), self.path.resolve())
        alias = self.path.with_name("alias.db")
        alias.symlink_to(self.path)
        with self.assertRaisesRegex(ValueError, "symbolic"):
            private_game_path(alias)
        self.path.parent.chmod(0o755)
        try:
            with self.assertRaisesRegex(ValueError, "0700"):
                private_game_path(self.path)
        finally:
            self.path.parent.chmod(0o700)
