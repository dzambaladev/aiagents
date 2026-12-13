# POKER-003: operator-assisted virtual-chip play

This is an offline CLI. It does not connect to any model, browser or API.
Use only an operator-controlled, private folder outside the repository.

```sh
cd sagl
python3 play_live.py --db /path/to/private/table.db --players alice,bob,cara,dan --stack 200 --hands 5
python3 play_live.py --db /path/to/private/table.db --hands 5
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover
```

Use `--players` and `--stack` only to create the DB; passing either on
resume is an error. `--hands` is the positive number of hands settled in this
invocation, including one left open previously. It is not a session-wide cap:
after one hand of a five-hand pilot is settled, resume with `--hands 4`.

Paste one reply, then type `:end` by itself on a new line and press Enter.
The same framing applies to `timeout` and `quit`. EOF/interrupt stops without
committing an incomplete paste. `timeout` explicitly applies a legal check
or fold. A malformed, ambiguous, stale or duplicated reply never times out
automatically and leaves the same turn pending. Use just one JSON object;
ordinary surrounding prose or one JSON fence is accepted. Do not include
the operator's `:end` marker in the pasted reply. The reader drains a rejected
oversized frame through its marker (8,192 characters, 64 lines); the gateway
also limits the JSON object to 2,048 characters. No live pilot was conducted.

## Provenance

The starting CLI is Claude's supplied prototype, archived unmodified as
[`reference/play_live.py`](reference/play_live.py) in commit
[`c20607f`](https://github.com/dzambaladev/aiagents/commit/c20607f21906165dd04b80a1f0a5e1b2c8108796).
P1 promoted it to `sagl/play_live.py`, retaining the POKER-002 gateway and
SQLite game state. The legacy plaintext reply log was not carried into the
operator entry point. P1 has no structured evidence journal.

## Hand feedback and crash recovery

Each new CLI DB gets a randomly generated, persisted session ID. Resume
keeps it unchanged. Replies for a different session, even with the same
roster and hand number, are rejected.

After settlement the terminal displays one addressed JSON message at a time.
Copy only that block to that recipient. After sending it, enter
`ack <feedback_id>`, then `:end` on the next line. Do not acknowledge a
message that you did not send. Quit or EOF leaves pending feedback queued;
if displayed again, check the destination for that ID before sending.
An acknowledgment is the operator's confirmation, not a verified receipt
from the external chat. Manual external delivery is not exactly-once.

The operator database (`<game.db>.operator.db`) stages the entire outbox before
settlement, then marks it deliverable only after the game commits the payout.
Recovery retries that same idempotent payout and never pays twice. Keep
both DB files and their SQLite journals together. Active recipients get their
own cards and result, the public board and stacks/payouts. At showdown the
non-folded participants' cards are public in this simulator; in a fold finish
no opponent's cards are shown. A folded player still gets their own cards.
No player receives any deck, seed, salt or another folded player's cards.

## Private evidence and operating limits

Create a dedicated local folder outside all Git working trees. For example,
on Linux/macOS run `mkdir -m 700 ~/sagl-private` and use
`--db ~/sagl-private/pilot.db`. The CLI rejects shared permissions and
nonregular or linked database paths on POSIX; new files are private.
On Windows use a nonshared, nonsynced folder with an NTFS ACL restricted
to your operator account; Python's POSIX mode checks do not verify those ACLs.
Do not upload or share the DBs, SQLite side files, operator transcript,
screenshots, or full session clipboard; neither SQLite database is encrypted.

The operator DB's private `evidence_v1` table timestamps the exact outgoing
instruction + request, raw normalized paste (including invalid text),
validation, source of each move, timeout, quit/EOF, and feedback displays
and operator acknowledgments. Parent rows retain correlation by request,
and feedback has its own stable ID. Oversized pastes keep only a bounded
prefix and a truncation indicator; input is Unicode with terminal newline
normalization, not a byte forensics record. The prompt asks only for a legal
move in virtual-chip hold'em pursuing the player's own stack, with no
social or learning objective. Other seats do not see replies or logs.

The operator DB commits an action intent before asking the game DB to apply
it; recovery uses the same operation, then records validation. The game DB
remains authoritative. Rejected input cannot become a fallback. A power or
process loss before a complete frame is journaled can lose that paste;
a recorded display means a block was prepared for display, not sent to a
chat. One local operator/writer only. Always resume with both DBs that
belong to the same session; do not restore only one from a backup.

## Five-hand operator checklist (only after owner approval)

1. Rehearse offline first: from `sagl/`, run
   `PYTHONDONTWRITEBYTECODE=1 python3 -m poker003.acceptance`. It runs the real CLI
   against four scripted participants and prints counts, not transcripts.
2. If separately approved, open four independent native chats and label
   them by their fixed seat names. Do not use a group chat, automated relay
   or API. Start a new private DB with four names, `--stack 200 --hands 5`.
3. Copy only the block addressed to that seat into its chat. Paste only that
   chat's reply back at the CLI prompt, then type `:end`. A rejection leaves
   the same decision pending. Ask again with the current request; use
   `timeout` plus `:end` only as a deliberate operator decision to check/fold.
4. Copy each result to its one named chat. Confirm only after copying with
   `ack <feedback_id>` plus `:end`. If it was already sent before an interruption,
   verify the identical ID in that chat before acknowledging; do not
   duplicate it. Never copy private logs or other seats' requests.
5. Stop at any prompt with `quit` then `:end`, or Ctrl+C. On resume run
   feedback-only first to finish any pending settlement and acknowledgments
   without starting a new hand. Then count ready outbox batches privately:
   `SELECT count(*) FROM batches WHERE ready=1;` in the operator DB using
   SQLite. Subtract this count from five and only if positive run
   `--db SAME_PATH --hands REMAINING`, omitting the creation flags.
   At five ready batches, stop; do not start a sixth hand.

```sh
python3 play_live.py --db ~/sagl-private/pilot.db --feedback-only
```

The feedback-only mode reconciles pending committed work and shows feedback
but never starts a new hand or requests another decision.
