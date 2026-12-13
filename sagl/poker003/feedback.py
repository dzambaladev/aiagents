"""Durable per-recipient feedback outbox over the unchanged POKER-002 table."""

import json
from pathlib import Path
import sqlite3

from poker002.gateway import encode
from poker002.storage import StorageError


def feedback_items(state):
    hand = state.hand
    if hand is None or not hand.complete:
        raise StorageError("feedback requires a completed hand")
    result = hand.settlement
    showdown = hand.street.value == "showdown"
    public = [{"seat": i, "participant": s.participant,
               "cards": list(map(str, hand.hole_cards(i)))}
              for i, s in enumerate(state.seats)
              if showdown and s and hand.seated[i] and not hand.folded[i]]
    stacks = [{"seat": i, "participant": s.participant,
               "stack": hand.stacks[i] if hand.seated[i] else s.stack,
               "payout": result.payouts[i], "refund": result.refunds[i]}
              for i, s in enumerate(state.seats) if s]
    for i, seat in enumerate(state.seats):
        if seat is None:
            continue
        net = result.payouts[i] + result.refunds[i] - result.contributions[i]
        yield {
            "version": 1, "kind": "hand_feedback", "session_id": state.session_id,
            "hand_id": state.hand_id, "feedback_id": f"{state.hand_id}:feedback:{i}",
            "recipient": {"seat": i, "participant": seat.participant},
            "board": list(map(str, hand.board)), "showdown": showdown,
            "shown_cards": public, "stacks_and_payouts": stacks,
            "own_result": {
                "cards": list(map(str, hand.hole_cards(i))) if hand.seated[i] else [],
                "participated": hand.seated[i], "folded": hand.folded[i],
                "contributed": result.contributions[i],
                "payout": result.payouts[i], "refund": result.refunds[i],
                "net": net, "stack": hand.stacks[i] if hand.seated[i] else seat.stack,
            },
        }


class Outbox:
    """Stage private messages before payout; publish only after payout is durable."""

    def __init__(self, game_path, session_id):
        path = Path(str(game_path) + ".operator.db")
        path.touch(mode=0o600, exist_ok=True)
        self.db = sqlite3.connect(path)
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA synchronous=FULL")
            with self.db:
                self.db.execute("""CREATE TABLE IF NOT EXISTS session (
                    id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL,
                    session_id TEXT NOT NULL)""")
                self.db.execute("INSERT OR IGNORE INTO session VALUES(1,1,?)", (session_id,))
                if self.db.execute("SELECT version,session_id FROM session").fetchone() != (1, session_id):
                    raise StorageError("operator DB belongs to another session or version")
                self.db.execute("""CREATE TABLE IF NOT EXISTS batches (
                    hand_id TEXT PRIMARY KEY, before_seq INTEGER NOT NULL, ready INTEGER NOT NULL)""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS feedback (
                    id TEXT PRIMARY KEY, hand_id TEXT NOT NULL REFERENCES batches(hand_id),
                    seat INTEGER NOT NULL, participant TEXT NOT NULL, body TEXT NOT NULL,
                    acked INTEGER NOT NULL, UNIQUE(hand_id,seat))""")
        except BaseException:
            self.db.close()
            raise
        self.session_id = session_id

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def stage(self, table):
        state = table.trusted_table
        if state.session_id != self.session_id:
            raise StorageError("feedback session mismatch")
        items = list(feedback_items(state))
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO batches VALUES(?,?,0)",
                            (state.hand_id, table.trusted_sequence))
            row = self.db.execute("SELECT before_seq,ready FROM batches WHERE hand_id=?",
                                  (state.hand_id,)).fetchone()
            if row != (table.trusted_sequence, 0):
                raise StorageError("feedback stage does not match the game")
            for item in items:
                dest = item["recipient"]
                self.db.execute("INSERT OR IGNORE INTO feedback VALUES(?,?,?,?,?,0)", (
                    item["feedback_id"], state.hand_id, dest["seat"], dest["participant"], encode(item),
                ))
            existing = self.db.execute("SELECT body FROM feedback WHERE hand_id=? ORDER BY seat",
                                       (state.hand_id,)).fetchall()
            if existing != [(encode(item),) for item in items]:
                raise StorageError("staged feedback does not match the completed hand")

    def recover(self, table):
        """Retry a staged settlement; return 1 only if payout was newly written."""
        state = table.trusted_table
        if state.session_id != self.session_id:
            raise StorageError("feedback session mismatch")
        pending = self.db.execute("SELECT hand_id,before_seq FROM batches WHERE ready=0").fetchall()
        if not pending:
            return 0
        if len(pending) != 1:
            raise StorageError("more than one unfinished feedback batch")
        hand_id, before = pending[0]
        applying = table.trusted_sequence == before and state.hand_id == hand_id and state.hand.complete
        previously_paid = table.trusted_sequence == before + 1 and state.hand is None
        if not (applying or previously_paid):
            raise StorageError("game and unsettled feedback batch are out of sync")
        table.settle(f"pay-{hand_id}", hand_id)  # idempotent after the game commit
        with self.db:
            self.db.execute("UPDATE batches SET ready=1 WHERE hand_id=?", (hand_id,))
        return int(applying)

    def next_pending(self):
        row = self.db.execute("""SELECT body FROM feedback JOIN batches USING(hand_id)
            WHERE ready=1 AND acked=0 ORDER BY before_seq,seat LIMIT 1""").fetchone()
        return json.loads(row[0]) if row else None

    def acknowledge(self, item, *, on_ack=None):
        dest = item["recipient"]
        if item["session_id"] != self.session_id:
            raise StorageError("feedback acknowledgment session mismatch")
        with self.db:
            cur = self.db.execute("""UPDATE feedback SET acked=1
                WHERE id=? AND hand_id=? AND seat=? AND participant=? AND body=?
                AND hand_id IN (SELECT hand_id FROM batches WHERE ready=1)""",
                (item["feedback_id"], item["hand_id"], dest["seat"], dest["participant"], encode(item)))
            if cur.rowcount != 1:
                raise StorageError("unknown feedback acknowledgment")
            if on_ack is not None:
                on_ack()
