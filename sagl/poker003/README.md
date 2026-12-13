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
