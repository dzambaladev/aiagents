"""Private operator evidence and recovery over the POKER-002 command journal."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat

from poker002.gateway import Binding, GatewayError, encode
from poker002.storage import StorageError


def private_game_path(path):
    path = path.expanduser().absolute()
    if path.is_symlink():
        raise ValueError("game DB must not be a symbolic link")
    parent = path.parent.resolve(strict=True)
    path = parent / path.name
    if any((p / ".git").is_file() or (p / ".git" / "HEAD").is_file()
           for p in (parent, *parent.parents)):
        raise ValueError("keep session files outside Git working trees")
    if os.name == "posix":
        st = parent.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("DB folder must be owned by you with permissions 0700")
        os.umask(0o077)  # standalone operator process; also protect SQLite side files
    for base in (path, Path(str(path) + ".operator.db")):
        for candidate in (base, *(Path(str(base) + x) for x in ("-journal", "-wal", "-shm"))):
            try:
                st = candidate.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError("session files must be regular, unlinked files")
            if os.name == "posix" and (st.st_uid != os.getuid() or st.st_mode & 0o077):
                raise ValueError("session files must be owned by you with permissions 0600")
    return path


class Evidence:
    def __init__(self, outbox):
        self.db = outbox.db
        self.session_id = outbox.session_id
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS evidence_v1 (
                seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, at_utc TEXT NOT NULL,
                session_id TEXT NOT NULL, hand_id TEXT, turn_id TEXT, request_id TEXT,
                seat INTEGER, participant TEXT, feedback_id TEXT,
                parent INTEGER REFERENCES evidence_v1(seq), payload TEXT NOT NULL)""")

    def record(self, kind, context, payload, *, parent=None, commit=True):
        q = (kind, datetime.now(timezone.utc).isoformat(), self.session_id,
             *(context.get(k) for k in ("hand_id", "turn_id", "request_id",
                                        "seat", "participant", "feedback_id")),
             parent, encode(payload))
        row = self.db.execute("""INSERT INTO evidence_v1
            (kind,at_utc,session_id,hand_id,turn_id,request_id,seat,participant,feedback_id,parent,payload)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""", q)
        if commit:
            self.db.commit()
        return row.lastrowid

    def context_for_feedback(self, item):
        hand_id = item["hand_id"]
        # Feedback has its own identity; where available, keep a link to
        # the last action request as additional context, not its recipient.
        row = self.db.execute("""SELECT turn_id,request_id FROM evidence_v1
                              WHERE kind='request' AND hand_id=?
                              ORDER BY seq DESC LIMIT 1""", (hand_id,)).fetchone()
        return {"hand_id": hand_id, "feedback_id": item["feedback_id"], **item["recipient"],
                "turn_id": row[0] if row else None, "request_id": row[1] if row else None}

    def prepare(self, context, frame, candidate, seq, request_row):
        return self.record("input", context, {
            "frame": frame.kind, "raw": frame.raw, "truncated": frame.truncated,
            "candidate": candidate, "before_game_seq": seq,
        }, parent=request_row)

    def recover(self, table):
        pending = self.db.execute("""SELECT i.seq, i.hand_id, i.turn_id, i.request_id,
            i.seat,i.participant,i.payload FROM evidence_v1 i
            WHERE i.kind='input'
            AND NOT EXISTS (SELECT 1 FROM evidence_v1 r WHERE r.kind='validation' AND r.parent=i.seq)
            ORDER BY i.seq""").fetchall()
        if len(pending) > 1:
            raise StorageError("multiple unresolved input records")
        if not pending:
            return None
        seq, hand, turn, request, seat, who, payload = pending[0]
        context = dict(hand_id=hand, turn_id=turn, request_id=request, seat=seat, participant=who)
        data = json.loads(payload)
        before = data["before_game_seq"]
        if table.trusted_table.session_id != self.session_id or table.trusted_sequence not in (before, before + 1):
            raise StorageError("game and evidence journal are out of sync")
        binding = Binding(self.session_id, hand, seat, who)
        origin = "operator_timeout" if data["frame"] == "timeout" else "participant_reply"
        try:
            if origin == "operator_timeout":
                receipt = table.fallback(f"to-{before}", binding, turn)
            else:
                receipt = json.loads(table.respond(binding, data["candidate"]))
            if table.trusted_sequence != before + 1:
                raise StorageError("accepted input did not match the journal position")
            protocol = table.trusted_table._active()
            event = protocol.trusted_events[receipt["first_event"]]
            detail = json.loads(event.details_json)
            move = detail["move"] if origin == "operator_timeout" else detail["request"]["move"]
            result = {"result": "accepted", "origin": origin, "receipt": receipt,
                      "move": move, "game_seq": table.trusted_sequence}
        except GatewayError as exc:
            if table.trusted_sequence != before:
                raise StorageError("rejected input changed the game") from exc
            result = {"result": "rejected", "origin": origin, "error": exc.code,
                      "game_seq": table.trusted_sequence}
        self.record("validation", context, result, parent=seq)
        return result

    def reject(self, context, frame, error, seq, request_row):
        # Invalid evidence and its validation outcome commit together; it is
        # never a recoverable game input.
        with self.db:
            event_id = self.record("input", context, {
                "frame": frame.kind, "raw": frame.raw, "truncated": frame.truncated,
                "candidate": None, "before_game_seq": seq,
            }, parent=request_row, commit=False)
            self.record("validation", context, {
                "result": "rejected", "origin": "participant_reply",
                "error": str(error), "game_seq": seq,
            }, parent=event_id, commit=False)
