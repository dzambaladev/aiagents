# POKER-002: acceptance report

**PASS.** The complete P1–P5 cycle passed. Fresh-clone validation completed
at 2026-12-13 10:57:27 UTC. The work is on `sagl-poker-002` only; it has
not been merged. No blocking defects in the accepted POKER-001 engine were
observed during this cycle.

- [Approved contract](https://github.com/dzambaladev/aiagents/blob/528b59b9977fcf1d15b003c187c4e5300bdfa020/sagl/POKER-002.md)
- [Accepted POKER-001 base](https://github.com/dzambaladev/aiagents/commit/d0362d3e95536c9c46f6b2f2f10069a2735a1cf3)
- [Code diff against the contract commit](https://github.com/dzambaladev/aiagents/compare/528b59b9977fcf1d15b003c187c4e5300bdfa020...c02975c1998ab694dd74c46492bd1fcedc4a90df)
- [Checkpoints](CHECKPOINT.md) · [Usage and architecture](../../poker002/README.md)

| Stage | Implementation | Checkpoint | Passing tests |
| --- | --- | --- | ---: |
| P1 | [`0839e3b1fa84`](https://github.com/dzambaladev/aiagents/commit/0839e3b1fa840ac434bce5472150870c733d2f42) | [`f2aedbd5f39b`](https://github.com/dzambaladev/aiagents/commit/f2aedbd5f39b6edc3cffc2c8b487c208f63a0cce) | 51 |
| P2 | [`3dbae244a041`](https://github.com/dzambaladev/aiagents/commit/3dbae244a041099778de8438359236fae6012b1f) | [`5620f0e623f0`](https://github.com/dzambaladev/aiagents/commit/5620f0e623f01f407f4ffa17dd4f76096bc01134) | 56 |
| P3 | [`97ee8cde2fb7`](https://github.com/dzambaladev/aiagents/commit/97ee8cde2fb7f882f22c57b2e2f3d407bb216f93) | [`18ded5a987f1`](https://github.com/dzambaladev/aiagents/commit/18ded5a987f1b94cf9dd970be377e771ca34cc23) | 62 |
| P4 | [`fd64fd6c66db`](https://github.com/dzambaladev/aiagents/commit/fd64fd6c66dba40a8ccd5c851aff57057934cadf) | [`38f365093787`](https://github.com/dzambaladev/aiagents/commit/38f365093787927c6d68a1471284474462e67b98) | 69 |
| P5 | [`c02975c1998a`](https://github.com/dzambaladev/aiagents/commit/c02975c1998ab694dd74c46492bd1fcedc4a90df) | [P5 checkpoint](CHECKPOINT.md#p5--pass) | 71 |

## Reproduce

```sh
git clone --branch sagl-poker-002 --single-branch https://github.com/dzambaladev/aiagents.git
cd aiagents
git checkout --detach c02975c1998ab694dd74c46492bd1fcedc4a90df
git diff --check 528b59b9977fcf1d15b003c187c4e5300bdfa020..HEAD
git diff --exit-code d0362d3e95536c9c46f6b2f2f10069a2735a1cf3 HEAD -- sagl/POKER-001.md sagl/poker001 sagl/runs/POKER-001
cd sagl
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover
PYTHONDONTWRITEBYTECODE=1 python3 -m poker002.acceptance --hands-per-session 100
PYTHONDONTWRITEBYTECODE=1 python3 -m poker002.acceptance --manual-demo
```

Fresh clone: Python 3.12.16, SQLite 3.53.1. **71 tests OK in 0.753 s**:
48 unchanged POKER-001 tests and 23 POKER-002 tests; no failures, errors
or skips. The checkout was clean before and after running the commands.
The code diff adds files only under `sagl/poker002/` and
`sagl/runs/POKER-002/`; the contract and POKER-001 are unchanged. The
remote `main` still points to `3fc8955cb27ce7cee3125668b5d87ea2712bd3cb`.

## Sequential acceptance evidence

- Ten paired sessions: configured capacities 2–6, two seeds (20261213,
  20261214), 100 hands per session. Each continuous run was paired with
  a restored run using the same deals and bot inputs. **1,000 matched
  hands per mode**, 2,000 executions total, not 2,000 independent deals.
- Actual funded seats at deal per mode, after roster changes: 2: 206,
  3: 200, 4: 200, 5: 200, 6: 194.
- Per mode: 9,610 committed operations, 6,396 bot decisions, 56 timeouts,
  32 disconnects and 32 separate disconnect fallback actions, 32 reconnects,
  30 leaves, 30 joins, 1,034 rebuys, 771 showdowns, 229 fold finishes.
  The policy rebuys exactly 40 virtual chips only at zero stack.
- Chip conservation and base-engine card/hand invariants were checked at
  every transition. No divergence in per-hand checkpoints, ending states,
  receipts or journal fingerprints.
- Restore mode: 30 injected interruptions before committing the first
  response of selected hands, with pending input unchanged after reopen; 30
  post-commit restarts and identical duplicate-response checks; 40
  between-hand restarts and identical duplicate-settlement checks. P4
  unit tests separately forced actual process exits before and after
  committing a nonfinal action and verified the original commitment.
- Identical aggregate fingerprint in both modes:
  `cfa51c4aec93151e752320dc8b8387044d15d49abac9281df8ea70f1289026f3`.
  The complete integration JSON and manual example matched byte-for-byte
  between the development run and GitHub fresh clone (SHA-256 respectively
  `ce80d5ceb49a94875b51e89532c4659f4a79b15307295c1613e6bffed043d5f3` and
  `23df54c99135d940f14bc578c298dd73f9333fb328b88a3a7a83bd09f70b3abd`).
  Per-session fingerprints are printed by the reproduction command.

### Manual JSON exchange (no model)

For the trusted Alice/seat 0 binding, the gateway issued request
`g-0-0` on turn `demo-1:0`. The fixture supplied this literal response:

```json
{"version":1,"session_id":"demo","hand_id":"demo-1","turn_id":"demo-1:0","request_id":"g-0-0","move":"fold"}
```

Event range 1–1, complete=true, no next turn. The settled stacks were
19 and 21. Resending the same response with the original binding after
reopening the settled session returned the identical receipt without
changing the stacks.

## Implementation and limits

`Table` wraps the accepted hand engine, keeping named seats, stacks and
an explicit ledger. It preserves the clockwise moving-button convention
into heads-up. Seat changes and reconnect occur between hands. On
disconnect, fallback plays when due and the remaining seat balance stays
parked until reconnect or explicit cash-out. A timeout is a separate
operator event and does not park the seat.

`Gateway` issues stable per-turn JSON requests with a trusted binding:
only own cards, authorized game state and public action history. It never
exports the deal, seed or audit salt. `StoredTable` commits a versioned
snapshot, command and receipt atomically; deal material is in a separate
restricted table. Replay uses committed inputs without consulting bots.

One trusted local writer; no encryption or network authentication. The
whole DB and journal require local protection. Restore replays the full
journal using the same engine and detects inconsistent edits, not a
privileged full database rewrite or rollback. No live models, money,
network services, chat, AGM, paid APIs or deployment. No conclusion
about model behavior or social learning follows from these fixtures.

The four native P2–P5 one-time runs were verified finished and disabled.
There is no repeating schedule or next launch.
