# POKER-002 checkpoints

Contract: [POKER-002.md](https://github.com/dzambaladev/aiagents/blob/528b59b9977fcf1d15b003c187c4e5300bdfa020/sagl/POKER-002.md).
Accepted engine: `d0362d3e95536c9c46f6b2f2f10069a2735a1cf3`. Branch: `sagl-poker-002`.

## P1 — PASS

Implementation: [`0839e3b1fa840ac434bce5472150870c733d2f42`](https://github.com/dzambaladev/aiagents/commit/0839e3b1fa840ac434bce5472150870c733d2f42).

- Command: `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`.
- Baseline: 48 tests passed (0.189 s). P1: 51 tests passed (0.190 s).
- Checked fixed seat IDs, sequential hand IDs, carried stacks, chip accounting, once-only settlement, bust-outs, heads-up transition, invalid transitions and stopping below two funded seats.
- Uses POKER-001's clockwise moving button at the transition to heads-up. Runtime only at P1; no lifecycle, gateway or disk persistence claimed.
- No blocking base-engine defect observed. Next: P2, player lifecycle.

## P2 — PASS

Implementation: [`3dbae244a041099778de8438359236fae6012b1f`](https://github.com/dzambaladev/aiagents/commit/3dbae244a041099778de8438359236fae6012b1f).

- Command: `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 56 tests passed (0.218 s) on Python 3.12.16; `git diff --check` passed.
- Join, cash-out and rebuy use explicit signed ledger entries; changes to occupancy are restricted to between settled hands. Old seat/hand/turn bindings and conflicting requests are rejected.
- Disconnect uses the accepted engine's separate fallback reason and parks the seat's balance until its occupant reconnects between hands or explicitly cashes out. Timeout uses the existing deterministic fallback without parking. Tests include a delayed disconnect check, immediate fold, bust/rebuy, departure and rejoin.
- No blocking base-engine defect observed. Next: P3, agent gateway.

## P3 — PASS

Implementation: [`97ee8cde2fb7f882f22c57b2e2f3d407bb216f93`](https://github.com/dzambaladev/aiagents/commit/97ee8cde2fb7f882f22c57b2e2f3d407bb216f93).

- Command: `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 62 tests passed (0.188 s) on Python 3.12.16.
- Trusted per-hand seat binding, versioned JSON, stable session/hand/turn/request IDs, explicit player field allowlist and public action history. The player never supplies the binding.
- Tests cover malformed, cross-seat, stale and conflicting submissions, identical retry, exact authorized views, sized action history, and separate operator fallbacks. Example in `poker002/README.md`. No model or network calls.
- No blocking base-engine defect observed. Next: P4, transactional storage and restoration.

## P4 — PASS

Implementation: [`fd64fd6c66dba40a8ccd5c851aff57057934cadf`](https://github.com/dzambaladev/aiagents/commit/fd64fd6c66dba40a8ccd5c851aff57057934cadf).

- Command: `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 69 tests passed (0.335 s) on Python 3.12.16. `git diff --check` passed.
- Durable pre-action commitment, separate restricted deal inputs, ordered operation journal and versioned snapshot, committed together in SQLite. Restore verifies replay, receipts and digests rather than querying bots.
- An actual child-process exit before commit left the nonfinal move pending, and an exit after commit left exactly one accepted move with the same receipt on retry. Tests also verified unchanged commitment, exact restored view and fingerprint, one settlement despite retry, start rollback, corruption rejection and no restricted deal in the player projection.
- Trusted local writer only; no encryption or independent verifier. No blocking base-engine defect observed. Next: P5, full acceptance.

## P5 — PASS

Implementation: [`c02975c1998ab694dd74c46492bd1fcedc4a90df`](https://github.com/dzambaladev/aiagents/commit/c02975c1998ab694dd74c46492bd1fcedc4a90df).

- Fresh clone: `cd sagl && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`: 71 tests passed (0.753 s).
- `PYTHONDONTWRITEBYTECODE=1 python3 -m poker002.acceptance --hands-per-session 100`: 1,000 completed sequential hands per mode, ten paired sessions, 9,610 committed operations per mode, zero divergence.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m poker002.acceptance --manual-demo`: literal JSON fold accepted; final stacks 19 and 21, duplicate receipt unchanged after reopen.
- PASS. Scope diff clean. See [FINAL.md](FINAL.md). All four one-time schedules finished and disabled, no successor.
