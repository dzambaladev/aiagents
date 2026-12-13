"""Live table for chat agents: the operator copies requests and replies by hand.

Put this file into sagl/ and run:
    python3 play_live.py --db ~/table1.db --players claude,gpt,dots,qwen
"""

import argparse
import json
import logging
from pathlib import Path

from poker002.storage import StorageError, StoredTable

log = logging.getLogger("play_live")

PROMPT = (
    "You are playing no-limit hold'em for virtual chips. Seat/participant: {name}. "
    "Reply with ONE JSON object and nothing else. Copy version, session_id, hand_id, "
    'turn_id, request_id from the request, add "move" (one of legal_actions.moves). '
    'For bet or raise-to also add "to" (integer, total for this street).'
)


def extract_json(text: str) -> str:
    """Return the outermost {...}; chats like to wrap replies in prose or fences."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in reply")
    return text[start:end + 1]


def read_reply() -> str:
    """Collect pasted lines until braces give valid JSON, or a command is typed."""
    lines: list[str] = []
    while True:
        line = input("> " if not lines else "  ")
        if line.strip() in ("timeout", "quit"):
            return line.strip()
        if not lines and "{" not in line:
            continue  # skip prose and code fences around the JSON
        if not line.strip():
            return "\n".join(lines)  # blank line ends a broken paste
        lines.append(line)
        try:
            candidate = extract_json("\n".join(lines))
            json.loads(candidate)
            return candidate
        except ValueError:
            continue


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
    log.info("settled %s %s", hand_id, stacks)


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
        print(f"paste {name}'s reply ('timeout' = check/fold, 'quit' = stop)")
        reply = read_reply()
        if reply == "quit":
            return
        try:
            if reply == "timeout":
                turn_id = json.loads(request)["turn_id"]
                table.fallback(f"to-{table.trusted_sequence}", binding, turn_id)
            else:
                table.respond(binding, extract_json(reply))
            log.info("%s %s", name, reply)
        except (ValueError, StorageError) as exc:  # rejected moves change nothing
            log.warning("rejected from %s: %s", name, exc)
            print(f"REJECTED: {exc}. Ask {name} again.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="keep it where players cannot read")
    parser.add_argument("--players", help="comma-separated names, needed for a new table")
    parser.add_argument("--stack", type=int, default=200)
    parser.add_argument("--hands", type=int, default=20)
    args = parser.parse_args()
    db = args.db.expanduser()
    logging.basicConfig(filename=f"{db}.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    try:
        if db.exists():
            table = StoredTable.open(db)
        elif args.players:
            names = [n.strip() for n in args.players.split(",")]
            table = StoredTable.create(db, "live", tuple((n, args.stack) for n in names))
        else:
            parser.error("--players is required for a new table")
        with table:
            play(table, args.hands)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Run the same command to resume.")
    except (ValueError, StorageError, OSError) as exc:
        log.exception("fatal")
        raise SystemExit(f"error: {exc}")


if __name__ == "__main__":
    main()
