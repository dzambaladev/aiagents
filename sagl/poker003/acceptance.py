"""Exercise the manual CLI with four scripted seats and no chat or network."""

from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
from queue import Empty, Queue
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from poker002.gateway import encode
from poker002.storage import StoredTable


def check(condition, message):
    if not condition:
        raise AssertionError(message)


class Cli:
    def __init__(self, db, hands, create=False):
        args = [sys.executable, "-u", "play_live.py", "--db", str(db), "--hands", str(hands)]
        if create:
            args += ["--players", "alice,bob,cara,dan"]
        self.child = subprocess.Popen(
            args, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=Path(__file__).resolve().parents[1],
            env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.lines = Queue()
        self.reader = Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.child.stdout:
            self.lines.put(line.rstrip("\n"))
        self.lines.put(None)

    def step(self):
        body = None
        for _ in range(100):
            try:
                line = self.lines.get(timeout=10)
            except Empty:
                raise AssertionError("CLI stalled") from None
            if line is None:
                code = self.child.wait(timeout=5)
                check(code == 0, "CLI exited unsuccessfully: " + self.child.stderr.read())
                return None
            if line.startswith("{"):
                body = json.loads(line)
            if line.startswith("Paste reply") or line.startswith("After copying"):
                check(body is not None, "missing addressed JSON")
                return body
        raise AssertionError("unexpected extra terminal lines")

    def send(self, text):
        self.child.stdin.write(text + "\n:end\n")
        self.child.stdin.flush()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.child.poll() is None:
            self.child.kill()
        self.child.wait(timeout=5)
        self.reader.join(timeout=5)
        for pipe in (self.child.stdin, self.child.stdout, self.child.stderr):
            pipe.close()


def verify_request(db, turn):
    i = turn["player"]["seat"]
    with StoredTable.open(db) as s:
        t = s.trusted_table
        t.assert_invariants()
        h = t.hand
        who = t.seats[i].participant
        check(h.actor == i, "misaddressed request")
        check(turn == json.loads(s.request(s.bind(i, who))), "CLI projection differs from seat projection")
        own = set(turn["player"]["own_cards"])
        check(own == set(map(str, h.hole_cards(i))), "wrong private cards")
        for j in range(4):
            if i != j:
                check(not set(map(str, h.hole_cards(j))) & own, "opponent cards leaked")
        check(not {"deck", "seed", "salt", "shown_cards"} & turn["player"].keys(), "restricted payload")
        check(sum(h.stacks) + sum(h.contributions) == 800, "in-hand chips not conserved")
        return who


def verify_feedback(body, dealt, folded):
    hand = body["hand_id"]
    who = body["recipient"]["participant"]
    check(body["own_result"]["cards"] == dealt[hand][who], "wrong feedback recipient")
    check(body["showdown"] and len(body["board"]) == 5, "scripted hand did not reach showdown")
    shown = {row["participant"]: row["cards"] for row in body["shown_cards"]}
    check(shown == {p: cards for p, cards in dealt[hand].items() if p not in folded[hand]},
          "showdown disclosed folded cards or omitted public cards")
    check(sum(row["stack"] for row in body["stacks_and_payouts"]) == 800, "settled chips not conserved")
    check(not {"deck", "salt", "seed"} & body.keys(), "restricted feedback field")


def run():
    with TemporaryDirectory(prefix="sagl-poker003-") as tmp:
        db = Path(tmp) / "table.db"
        stable_feedback = {}
        acknowledged = set()
        dealt, folded = {}, {}
        stale = None
        interrupted_feedback = None
        interrupted_turn = None
        timeout_done = False
        expected_hand = None
        counts = Counter()
        actors = Counter()
        for phase in range(3):
            with Cli(db, 5 if phase == 0 else 4, create=phase == 0) as cli:
                for _ in range(150):
                    body = cli.step()
                    if body is None:
                        check(phase == 2, "CLI finished before recovery")
                        break
                    if body.get("kind") == "hand_feedback":
                        verify_feedback(body, dealt, folded)
                        fid = body["feedback_id"]
                        if phase == 0:
                            interrupted_feedback = body
                            counts["process_interruptions"] += 1
                            break
                        if interrupted_feedback is not None:
                            check(body == interrupted_feedback, "pending feedback changed on restart")
                            interrupted_feedback = None
                            counts["feedback_retry_verified"] += 1
                        check(fid not in acknowledged, "an acknowledged message was shown again")
                        stable_feedback[fid] = body
                        acknowledged.add(fid)
                        cli.send(f"ack {fid}")
                        continue
                    who = verify_request(db, body)
                    hand = body["hand_id"]
                    ord_ = int(hand.rsplit("-", 1)[1])
                    dealt.setdefault(hand, {})[who] = body["player"]["own_cards"]
                    folded.setdefault(hand, set())
                    if phase == 1 and ord_ == 2 and folded[hand]:
                        check(stale is None, "stale injection was not checked")
                        interrupted_turn = body
                        expected_hand = hand
                        counts["process_interruptions"] += 1
                        break
                    if interrupted_turn is not None:
                        check(body == interrupted_turn and hand == expected_hand, "resumed turn changed")
                        interrupted_turn = None
                        counts["turn_resume_verified"] += 1
                    if not counts["malformed_injected"]:
                        cli.send('{"not valid":')
                        counts["malformed_injected"] += 1
                        check(cli.step() == body, "malformed paste changed the turn")
                    if stale is not None:
                        cli.send(stale)
                        check(cli.step() == body, "stale/duplicate paste changed the turn")
                        stale = None
                        counts["stale_duplicate_injected"] += 1
                    legal = body["player"]["legal_actions"]["moves"]
                    if "check" in legal and not timeout_done:
                        cli.send("timeout")
                        timeout_done = True
                        continue
                    if not folded[hand]:
                        move = "fold"
                        folded[hand].add(who)
                    else:
                        move = "check" if "check" in legal else "call"
                    keys = ("version", "session_id", "hand_id", "turn_id", "request_id")
                    reply = encode({k: body[k] for k in keys} | {"move": move})
                    if not counts["fenced_injected"]:
                        stale = reply
                        cli.send(f"Here is my move:\n```json\n{reply}\n```\nDone.")
                        counts["fenced_injected"] += 1
                    else:
                        cli.send(reply)
                    actors[who] += 1
                else:
                    raise AssertionError("step budget exhausted")

        with StoredTable.open(db) as s:
            t = s.trusted_table
            t.assert_invariants()
            check(t.hand is None and t._number == 5, "expected five settled hands and no sixth deal")
            bound_final = sum(seat.stack for seat in t.seats)
            check(bound_final == 800, "final chip conservation")
            game_seq = s.trusted_sequence
        with closing(sqlite3.connect(db)) as state, closing(sqlite3.connect(str(db) + ".operator.db")) as ev:
            operations = dict(state.execute("SELECT kind, count(*) FROM events GROUP BY kind"))
            evidence = dict(ev.execute("SELECT kind, count(*) FROM evidence_v1 GROUP BY kind"))
            counts["validation_rejections"] = ev.execute("""SELECT count(*) FROM evidence_v1
                WHERE kind='validation' AND json_extract(payload,'$.result')='rejected'""").fetchone()[0]
            check(ev.execute("SELECT count(*) FROM feedback WHERE acked=1").fetchone() == (20,), "ack missing")
            check(ev.execute("SELECT count(*) FROM feedback").fetchone() == (20,), "duplicate feedback rows")
        check(operations.get("start") == operations.get("settle") == 5, "duplicated deal or payout")
        check(operations.get("response") == sum(actors.values()), "duplicated or missing reply")
        check(operations.get("timeout") == 1 and counts["validation_rejections"] == 2, "bad fallback or rejection")
        check(evidence.get("feedback_display") == 21 and evidence.get("feedback_ack") == 20, "bad feedback retry")
        check(len(actors) == 4 and len(acknowledged) == 20, "script did not cover all four participants")
        check(counts["feedback_retry_verified"] == counts["turn_resume_verified"] == 1, "restart coverage missing")
        return {"status": "PASS", "hands": 5, "participants": 4, "start_end_chips": [800, bound_final],
                "committed_operations": operations, "game_sequence": game_seq, "evidence_rows": evidence,
                "scripted_moves_by_recipient": actors, "checks": counts, "live_model_calls": 0}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, sort_keys=True))
