"""Live table for chat agents: the operator copies requests and replies by hand.

Put this file into sagl/ and run:
    python3 play_live.py --db ~/table1.db --players claude,gpt,dots,qwen
"""

import argparse
import json
import sys
from pathlib import Path

from poker002.storage import StorageError, StoredTable
from poker003.input import END, ReplyError, current_reply, read_frame

PROMPT = (
    "You are playing no-limit hold'em for virtual chips. Seat/participant: {name}. "
    "Reply with ONE JSON object and nothing else. Copy version, session_id, hand_id, "
    'turn_id, request_id from the request, add "move" (one of legal_actions.moves). '
    'For bet or raise-to also add "to" (integer, total for this street).'
)


def finish_hand(table: StoredTable) -> None:
    state = table.trusted_table
    hand, hand_id = state.hand, state.hand_id
    print(f"\n=== {hand_id} finished ===")
    print("board:", " ".join(map(str, hand.board)) or "-")
    if hand.street.value == "showdown":  # only hands that reached showdown are public
        for seat, occupant in enumerate(state.seats):
            if occupant and hand.seated[seat] and not hand.folded[seat]:
                print(f"  {occupant.participant}: {' '.join(map(str, hand.hole_cards(seat)))}")
    table.settle(f"pay-{hand_id}", hand_id)
    stacks = {s.participant: s.stack for s in state.seats if s}
    print("stacks:", stacks)


def play(table: StoredTable, hands: int) -> None:
    played = 0
    while played < hands:
        state = table.trusted_table
        if state.hand is None:
            if not state.can_start:
                print("Fewer than two funded players, table is over.")
                return
            table.start(f"start-{table.trusted_sequence}")
            state = table.trusted_table
        if state.hand.complete:
            finish_hand(table)
            played += 1
            continue
        seat = state.hand.actor
        name = state.seats[seat].participant
        binding = table.bind(seat, name)
        request = table.request(binding)
        print(f"\n----- send to {name} -----\n{PROMPT.format(name=name)}\n{request}\n-----")
        print(f"Paste reply (or type timeout/quit), then {END} alone on a new line.", flush=True)
        frame = read_frame(sys.stdin)
        if frame.kind in {"quit", "eof"}:
            print("Stopped. Resume with --db and --hands.")
            return
        try:
            decoded = json.loads(request)
            if frame.kind == "overflow":
                raise ReplyError("paste too large or too many lines")
            if frame.kind == "timeout":
                table.fallback(f"to-{table.trusted_sequence}", binding, decoded["turn_id"])
            else:
                table.respond(binding, current_reply(frame.raw, decoded))
        except ValueError as exc:
            print(f"REJECTED: {exc}. No move applied; retry the current turn.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="keep it where players cannot read")
    parser.add_argument("--players", help="comma-separated names, needed for a new table")
    parser.add_argument("--stack", type=int, help="starting stack; new table only (default 200)")
    parser.add_argument("--hands", type=int, default=20, help="hands settled in this invocation, including a resumed hand")
    args = parser.parse_args()
    if args.hands <= 0:
        parser.error("--hands must be positive")
    if args.stack is not None and args.stack <= 0:
        parser.error("--stack must be positive")
    db = args.db.expanduser()
    try:
        if db.exists():
            if args.players is not None or args.stack is not None:
                parser.error("--players and --stack only apply when creating a table; omit them to resume")
            table = StoredTable.open(db)
        elif args.players:
            names = [n.strip() for n in args.players.split(",")]
            table = StoredTable.create(db, "live", tuple((n, args.stack if args.stack is not None else 200) for n in names))
        else:
            parser.error("--players is required for a new table")
        with table:
            play(table, args.hands)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Run the same command to resume.")
    except (ValueError, StorageError, OSError) as exc:
        raise SystemExit(f"error: {exc}")


if __name__ == "__main__":
    main()
