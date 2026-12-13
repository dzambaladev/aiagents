# POKER-003 checkpoints

[Approved contract](https://github.com/dzambaladev/aiagents/blob/627525b52046d2dac717efd3d5989d1d43ef937e/sagl/POKER-003.md).
Accepted engine base `7f44adb4078e08d34ff2953bdaa40c5b58735c1b`.
Working branch `sagl-poker-003`. Original prototype commit `c20607f21906165dd04b80a1f0a5e1b2c8108796`, blob `142fe52417858364fb7a97be113cc948d38737f8`.

## P1 — PASS

Implementation: [`969850418fe37282fc996e3563a52433d8d732f5`](https://github.com/dzambaladev/aiagents/commit/969850418fe37282fc996e3563a52433d8d732f5).

- `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 71 baseline tests passed (0.927 s); 73 tests passed after integration (0.976 s).
- `PYTHONDONTWRITEBYTECODE=1 python3 play_live.py --help` returned successfully. Actual CLI subprocess test used quit, reopen and literal JSON fold; balances 19/21, one move and one settlement, retries unchanged. EOF leaves a pending turn.
- Preserved Claude's script unchanged. The active copy uses the existing gateway and SQLite engine; removed prototype plaintext logging from the active copy. Known input-framing issue remains P2 scope.
- No blocking base-engine defect observed. Next: P2.

## P2 — PASS

Implementation: [`d1776e67111c5b2cadc4b9a5d9ddd1b034b6bfe8`](https://github.com/dzambaladev/aiagents/commit/d1776e67111c5b2cadc4b9a5d9ddd1b034b6bfe8).

- `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 80 tests passed (1.342 s). `git diff --check` passed.
- Operator terminates each complete paste or command with `:end`. Bounded reader drains excess input through the marker, including fence and trailing prose; oversized, malformed, ambiguous, duplicate or stale input does not make a move.
- CLI tests prove fenced-paste recovery, stale replay rejection, distinct explicit timeout, and unchanged pending turn after invalid input plus EOF. Reader tests cover size/line limits, non-finite numbers, duplicate keys and EOF without terminator.
- Resume settles up to the invocation's `--hands`, including an active hand; explicit roster and stack flags are creation-only. No blocking base-engine defect observed. Next: P3.

## P3 — PASS

Implementation: [`e5179e9341c5903f89db522a45d537fd7aa60926`](https://github.com/dzambaladev/aiagents/commit/e5179e9341c5903f89db522a45d537fd7aa60926).

- `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 86 tests passed (1.538 s). `git diff --check` passed.
- Explicit recipient and stable feedback ID, public board and authorized showdown cards, individual result, payouts and balances. Folded opponents' cards are never sent. A second new CLI DB with the same roster rejected a prior table's reply unchanged.
- Durable operator outbox is staged before the idempotent game payout, published only after it commits, and acknowledged per recipient. Tests reopened on both sides of payout, after a pending display, and across duplicate or mismatched acknowledgments; payouts stayed once-only.
- Acknowledgment is operator-confirmed manual delivery, not verified remote receipt. No blocking base-engine defect observed. Next: P4.

## P4 — PASS

Implementation: [`4ccc86b507e6f50fe6b14db98ef1c70947ec0771`](https://github.com/dzambaladev/aiagents/commit/4ccc86b507e6f50fe6b14db98ef1c70947ec0771).

- `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 90 tests passed (1.778 s). `git diff --check` passed.
- Owner-only local evidence logs exact request blocks and accepted-size normalized raw frames, validation, source/move, and timed phase events; parent links connect them to the turn or feedback. Operator feedback acknowledgment and its evidence commit together.
- Tests cover correlation and exact content, before/after game-commit reconciliation, rejected data, timeout provenance, repeated feedback display, and private POSIX paths. No model call or real session data. Windows requires operator-managed ACLs.
- Neutral virtual-stack prompt only. No blocking base-engine defect observed. Next: P5.

## P5 — PASS

Implementation: [`20b73471eec7dba49a2968f83da74e38a4d7913c`](https://github.com/dzambaladev/aiagents/commit/20b73471eec7dba49a2968f83da74e38a4d7913c).

- Fresh clone: `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 92 tests passed (2.304 s).
- `PYTHONDONTWRITEBYTECODE=1 python3 -m poker003.acceptance`: five consecutive hands, four scripted participants, 64 accepted decisions, one explicit timeout, five settlements, 800 virtual chips throughout.
- Two process interruptions with a resumed pending turn and an identical pending feedback retry; 20 distinct acknowledgments, no duplicate game effects. Malformed and stale pastes rejected without advancing, fenced response accepted.
- See [FINAL.md](FINAL.md) for commands, evidence and limits. No live pilot. All four one-shot schedules finished and disabled.
