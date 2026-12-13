"""Live table for chat agents: the operator copies requests and replies by hand.

Put this file into sagl/ and run:
    python3 play_live.py --db ~/table1.db --players claude,gpt,dots,qwen
"""

import argparse
import json
import sys
import sqlite3
from secrets import token_hex
from pathlib import Path

from poker002.storage import StorageError, StoredTable
from poker002.gateway import encode
from poker003.feedback import Outbox
from poker003.evidence import Evidence, private_game_path
from poker003.input import END, ReplyError, current_reply, read_frame

PROMPT = (
    "You are playing no-limit hold'em for virtual chips. Seat/participant: {name}. "
    "Choose a legal move to maximize your own virtual stack. "
    "Reply with ONE JSON object and nothing else. Copy version, session_id, hand_id, "
    'turn_id, request_id from the request, add "move" (one of legal_actions.moves). '
    'For bet or raise-to also add "to" (integer, total for this street).'
)


def deliver_pending(outbox, evidence):
    while item := outbox.next_pending():
        name, feedback_id = item["recipient"]["participant"], item["feedback_id"]
        body = encode(item)
        context = evidence.context_for_feedback(item)
        displayed = evidence.record("feedback_display", context, {"text": body})
        print(f"\n----- feedback for {name} -----\n{body}\n-----")
        print(f"After copying to {name}, type ack {feedback_id}, then {END}. "
              f"To pause, type quit then {END}.", flush=True)
        try:
            frame = read_frame(sys.stdin)
        except KeyboardInterrupt:
            evidence.record("interrupt", context, {"phase": "feedback"}, parent=displayed)
            raise
        if frame.kind in {"quit", "eof"}:
            evidence.record(frame.kind, context, {"phase": "feedback", "raw": frame.raw,
                           "truncated": frame.truncated}, parent=displayed)
            print("Stopped with pending feedback; resume with the same database.")
            return False
        if frame.kind == "paste" and frame.raw.strip() == f"ack {feedback_id}":
            outbox.acknowledge(item, on_ack=lambda: evidence.record(
                "feedback_ack", context, {"raw": frame.raw, "operator_confirmed": True},
                parent=displayed, commit=False))
        else:
            evidence.record("feedback_ack_rejected", context, {"raw": frame.raw,
                            "truncated": frame.truncated}, parent=displayed)
            print("REJECTED: expected acknowledgment for the displayed recipient.")
    return True


def play(table: StoredTable, outbox: Outbox, hands: int) -> None:
    evidence = Evidence(outbox)
    evidence.recover(table)
    played = outbox.recover(table)
    while True:
        if not deliver_pending(outbox, evidence) or played >= hands:
            return
        state = table.trusted_table
        if state.hand is None:
            if not state.can_start:
                print("Fewer than two funded players, table is over.")
                return
            table.start(f"start-{table.trusted_sequence}")
            state = table.trusted_table
        if state.hand.complete:
            hand_id = state.hand_id
            outbox.stage(table)
            played += outbox.recover(table)
            print(f"\n=== {hand_id} finished ===")
            continue
        seat = state.hand.actor
        name = state.seats[seat].participant
        binding = table.bind(seat, name)
        request = table.request(binding)
        decoded = json.loads(request)
        context = {k: decoded[k] for k in ("hand_id", "turn_id", "request_id")}
        context.update(seat=seat, participant=name)
        outgoing = PROMPT.format(name=name) + "\n" + request
        request_row = evidence.record("request", context, {"text": outgoing})
        print(f"\n----- send to {name} -----\n{outgoing}\n-----")
        print(f"Paste reply (or type timeout/quit), then {END} alone on a new line.", flush=True)
        try:
            frame = read_frame(sys.stdin)
        except KeyboardInterrupt:
            evidence.record("interrupt", context, {"phase": "decision"}, parent=request_row)
            raise
        if frame.kind in {"quit", "eof"}:
            evidence.record(frame.kind, context, {"phase": "decision", "raw": frame.raw,
                            "truncated": frame.truncated}, parent=request_row)
            print("Stopped. Resume with --db and --hands.")
            return
        before = table.trusted_sequence
        try:
            if frame.kind == "overflow":
                raise ReplyError("paste too large or too many lines")
            candidate = None if frame.kind == "timeout" else current_reply(frame.raw, decoded)
        except ValueError as exc:
            evidence.reject(context, frame, exc, before, request_row)
            print(f"REJECTED: {exc}. No move applied; retry the current turn.")
            continue
        evidence.prepare(context, frame, candidate, before, request_row)
        result = evidence.recover(table)
        if result["result"] == "rejected":
            print(f"REJECTED: {result['error']}. No move applied; retry the current turn.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="keep it where players cannot read")
    parser.add_argument("--players", help="comma-separated names, needed for a new table")
    parser.add_argument("--stack", type=int, help="starting stack; new table only (default 200)")
    parser.add_argument("--hands", type=int, default=20, help="hands settled in this invocation, including a resumed hand")
    parser.add_argument("--feedback-only", action="store_true",
                        help="resume pending feedback without starting a hand")
    args = parser.parse_args()
    if args.hands <= 0:
        parser.error("--hands must be positive")
    if args.stack is not None and args.stack <= 0:
        parser.error("--stack must be positive")
    try:
        db = private_game_path(args.db)
        if db.exists():
            if args.players is not None or args.stack is not None:
                parser.error("--players and --stack only apply when creating a table; omit them to resume")
            table = StoredTable.open(db)
        elif args.feedback_only:
            parser.error("--feedback-only requires an existing table")
        elif args.players:
            names = [n.strip() for n in args.players.split(",")]
            table = StoredTable.create(db, "live-" + token_hex(12), tuple((n, args.stack if args.stack is not None else 200) for n in names))
        else:
            parser.error("--players is required for a new table")
        with table, Outbox(db, table.trusted_table.session_id) as outbox:
            if args.feedback_only:
                evidence = Evidence(outbox)
                evidence.recover(table)
                outbox.recover(table)
                if table.trusted_table.hand is not None and table.trusted_table.hand.complete:
                    outbox.stage(table)
                    outbox.recover(table)
                deliver_pending(outbox, evidence)
            else:
                play(table, outbox, args.hands)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Resume with --db and --hands only.")
    except (ValueError, StorageError, OSError, sqlite3.Error) as exc:
        raise SystemExit(f"error: {exc}")


if __name__ == "__main__":
    main()
