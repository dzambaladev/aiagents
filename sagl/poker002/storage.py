"""SQLite command journal, current snapshot, and separate restricted deal inputs."""

from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_bytes
import sqlite3

from poker001.core import Card, shuffled_deck
from .gateway import Binding, Gateway, decode_response, encode
from .table import Table, identifier

VERSION = 1
ENGINE = "d0362d3e95536c9c46f6b2f2f10069a2735a1cf3"
_DDL = (
    """CREATE TABLE head (
        id INTEGER PRIMARY KEY CHECK (id=1), version INTEGER NOT NULL,
        engine TEXT NOT NULL, config TEXT NOT NULL, seq INTEGER NOT NULL,
        chain TEXT NOT NULL, snapshot TEXT NOT NULL)""",
    """CREATE TABLE events (
        seq INTEGER PRIMARY KEY, op_id TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
        signature TEXT NOT NULL, payload TEXT NOT NULL, result TEXT NOT NULL,
        state_digest TEXT NOT NULL, chain TEXT NOT NULL)""",
    """CREATE TABLE restricted_deals (
        seq INTEGER PRIMARY KEY REFERENCES events(seq),
        deck TEXT NOT NULL, salt TEXT NOT NULL)""",
)
_LIFECYCLE = frozenset(("join", "leave", "rebuy", "reconnect"))


class StorageError(RuntimeError):
    """Storage is invalid, incompatible, or cannot apply the transaction safely."""


def _hash(value):
    return sha256(encode(value).encode("ascii")).hexdigest()


def _snapshot(table):
    protocol = table._protocol
    return encode({
        "version": VERSION, "session_id": table.session_id,
        "seats": [asdict(s) if s else None for s in table.seats],
        "ledger": [asdict(e) for e in table.ledger],
        "previous_button": table._previous_button, "hand_number": table._number,
        "current": None if protocol is None else {
            "id": table.hand_id, "commitment": protocol.commitment,
            "turn_id": protocol.turn_id, "complete": table.hand.complete,
            "stacks": table.hand.stacks, "contributions": table.hand.contributions,
            "event_count": len(protocol.trusted_events),
            "event_digest": _hash([asdict(e) for e in protocol.trusted_events]),
        },
    })


def _connect(path):
    db = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=rw", uri=True,
                         isolation_level=None)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db
    except BaseException:
        db.close()
        raise


def _apply(table, kind, payload, deal=None):
    if kind == "start":
        if deal is None:
            raise StorageError("missing restricted deal")
        deck, salt = deal
        hand_id = table.start(deck=deck, salt=salt)
        commitment = table._active().commitment
        if payload and payload != {"commitment": commitment}:
            raise StorageError("commitment does not match replay")
        return {"hand_id": hand_id, "commitment": commitment}
    if deal is not None:
        raise StorageError("unexpected restricted deal")
    if kind in _LIFECYCLE:
        return getattr(table, kind)(**payload)
    if kind == "settle":
        return asdict(table.settle(**payload))
    if kind == "disconnect":
        return asdict(table.disconnect(**payload))
    if kind == "timeout":
        return asdict(Gateway(table).fallback(Binding(**payload["binding"]),
                                              payload["turn_id"], payload["operation_id"]))
    if kind == "response":
        return json.loads(Gateway(table).respond(Binding(**payload["binding"]),
                                                 encode(payload["response"])))
    raise StorageError("unknown journal operation")


class StoredTable:
    """One local SQLite file per session; use this wrapper for all mutations.

    The player receives only request/view JSON. None of this object, its
    bindings, failure-injection hook, snapshots, or DB files are transport data.
    """

    def __init__(self, db, *, before_commit=None):
        self._db = db
        self._before_commit = before_commit  # trusted test seam
        self._reload()

    @classmethod
    def create(cls, path, session_id, players, *, small_blind=1, big_blind=2, first_button=0):
        config = {"session_id": session_id, "players": tuple(players),
                  "small_blind": small_blind, "big_blind": big_blind, "first_button": first_button}
        table = Table(**config)  # validate before reserving the file
        Path(path).touch(mode=0o600, exist_ok=False)
        db = None
        try:
            db = _connect(path)
            db.execute("BEGIN IMMEDIATE")
            for ddl in _DDL:
                db.execute(ddl)
            db.execute("INSERT INTO head VALUES (1,?,?,?,?,?,?)",
                       (VERSION, ENGINE, encode(config), 0, _hash([VERSION, ENGINE, config]),
                        _snapshot(table)))
            db.commit()
            return cls(db)
        except BaseException:
            if db is not None:
                db.close()
            os.unlink(path)
            raise

    @classmethod
    def open(cls, path, *, before_commit=None):
        db = None
        try:
            db = _connect(path)
            return cls(db, before_commit=before_commit)
        except (sqlite3.Error, StorageError) as exc:
            if db is not None:
                db.close()
            raise StorageError(f"cannot open stored table: {exc}") from exc

    def close(self):
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _reload(self):
        db = self._db
        try:
            db.execute("BEGIN")
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise StorageError("SQLite integrity check failed")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageError("orphaned restricted deal")
            version, engine, cfg, target_seq, target_chain, snapshot = db.execute(
                "SELECT version,engine,config,seq,chain,snapshot FROM head WHERE id=1").fetchone()
            if (version, engine) != (VERSION, ENGINE):
                raise StorageError("unsupported persistence version or engine")
            config = json.loads(cfg)
            table = Table(**config)
            chain, seq = _hash([VERSION, ENGINE, config]), 0
            rows = db.execute("""SELECT e.seq,e.op_id,e.kind,e.signature,e.payload,e.result,
                                  e.state_digest,e.chain,d.deck,d.salt
                                  FROM events e LEFT JOIN restricted_deals d ON e.seq=d.seq
                                  ORDER BY e.seq""")
            for n, op_id, kind, sig, raw, result, digest, recorded_chain, deck, salt in rows:
                seq += 1
                if seq != n:
                    raise StorageError("noncontiguous event journal")
                payload = json.loads(raw)
                deal = None if deck is None else (
                    tuple(Card.parse(c) for c in json.loads(deck)), bytes.fromhex(salt))
                if kind == "start" and set(payload) != {"commitment"}:
                    raise StorageError("start event is missing its commitment")
                observed = _apply(table, kind, payload, deal)
                if encode(observed) != result or _hash(_snapshot(table)) != digest:
                    raise StorageError("replayed state or receipt differs")
                chain = _hash([chain, seq, op_id, kind, sig, payload, observed, digest])
                if chain != recorded_chain:
                    raise StorageError("journal digest differs")
            if (seq, chain, _snapshot(table)) != (target_seq, target_chain, snapshot):
                raise StorageError("head snapshot or journal tail differs")
            db.commit()
        except StorageError:
            db.rollback()
            raise
        except (sqlite3.Error, ValueError, TypeError, KeyError, IndexError, RecursionError, AssertionError) as exc:
            db.rollback()
            raise StorageError("invalid stored session") from exc
        self._table, self._seq, self._chain = table, seq, chain

    def _write(self, op_id, kind, payload, *, start=None):
        sig = _hash([kind, payload, start])
        db = self._db
        db.execute("BEGIN IMMEDIATE")
        changed = False
        try:
            current = db.execute("SELECT seq,chain FROM head WHERE id=1").fetchone()
            if current != (self._seq, self._chain):
                raise StorageError("writer is stale; reopen table")
            previous = db.execute("SELECT signature,result FROM events WHERE op_id=?",
                                  (op_id,)).fetchone()
            if previous is not None:
                if previous[0] != sig:
                    raise StorageError("operation ID already used with different input")
                db.commit()
                return json.loads(previous[1])
            seq = self._seq + 1
            deal = None
            if start is not None:
                seed, salt_hex = start
                if seed is None:
                    seed = int.from_bytes(token_bytes(32), "big")
                salt = token_bytes(32) if salt_hex is None else bytes.fromhex(salt_hex)
                deal = (shuffled_deck(seed), salt)
            changed = True
            result = _apply(self._table, kind, payload, deal)
            if kind == "start":
                payload = {"commitment": result["commitment"]}
            snapshot = _snapshot(self._table)
            digest = _hash(snapshot)
            chain = _hash([self._chain, seq, op_id, kind, sig, payload, result, digest])
            raw_result = encode(result)
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)",
                       (seq, op_id, kind, sig, encode(payload), raw_result, digest, chain))
            if deal is not None:
                db.execute("INSERT INTO restricted_deals VALUES (?,?,?)",
                           (seq, encode(tuple(map(str, deal[0]))), deal[1].hex()))
            db.execute("UPDATE head SET seq=?,chain=?,snapshot=? WHERE id=1", (seq, chain, snapshot))
            if self._before_commit is not None:
                self._before_commit(kind)
            db.commit()
        except BaseException:
            db.rollback()
            if changed:
                self._reload()
            raise
        self._seq, self._chain = seq, chain
        return json.loads(raw_result)

    @property
    def trusted_table(self):
        """Inspect and assert invariants; do not mutate this reference."""
        return self._table

    @property
    def trusted_sequence(self):
        return self._seq

    @property
    def trusted_fingerprint(self):
        return self._chain

    def start(self, operation_id, *, seed=None, salt=None):
        if seed is not None and type(seed) is not int:
            raise ValueError("seed must be an integer")
        if salt is not None and (type(salt) is not bytes or not 16 <= len(salt) <= 64):
            raise ValueError("invalid salt")
        return self._write("o:" + identifier(operation_id), "start", {},
                           start=[seed, None if salt is None else salt.hex()])

    def settle(self, operation_id, hand_id):
        return self._write("o:" + identifier(operation_id), "settle", {"hand_id": hand_id})

    def join(self, operation_id, seat, participant, chips):
        return self._write("o:" + identifier(operation_id), "join",
                           {"seat": seat, "participant": participant, "chips": chips})

    def leave(self, operation_id, seat, participant):
        return self._write("o:" + identifier(operation_id), "leave",
                           {"seat": seat, "participant": participant})

    def reconnect(self, operation_id, seat, participant):
        return self._write("o:" + identifier(operation_id), "reconnect",
                           {"seat": seat, "participant": participant})

    def rebuy(self, operation_id, seat, participant, chips):
        return self._write("o:" + identifier(operation_id), "rebuy",
                           {"seat": seat, "participant": participant, "chips": chips})

    def disconnect(self, operation_id, binding):
        operation_id = identifier(operation_id)
        if type(binding) is not Binding or binding.session_id != self._table.session_id:
            raise StorageError("invalid session binding")
        return self._write("o:" + operation_id, "disconnect", {
            "seat": binding.seat, "participant": binding.participant,
            "hand_id": binding.hand_id, "request_id": "d-" + operation_id,
        })

    def bind(self, seat, participant):
        return Gateway(self._table).bind(seat, participant)

    def request(self, binding):
        return Gateway(self._table).request(binding)

    def view(self, binding):
        return Gateway(self._table).view(binding)

    def respond(self, binding, message):
        if type(binding) is not Binding or binding.session_id != self._table.session_id:
            raise StorageError("invalid session binding")
        data = decode_response(message)
        # Never store rejected requests. Fixed binding/data IDs also preserve
        # committed receipts beyond settlement without applying again.
        key = "a:" + binding.hand_id + ":" + data["request_id"]
        result = self._write(key, "response", {"binding": asdict(binding), "response": data})
        return encode(result)

    def fallback(self, operation_id, binding, turn_id):
        if type(binding) is not Binding or binding.session_id != self._table.session_id:
            raise StorageError("invalid session binding")
        return self._write("o:" + identifier(operation_id), "timeout", {
            "binding": asdict(binding), "turn_id": turn_id, "operation_id": operation_id,
        })
