# POKER-003 acceptance report

**PASS**, offline tooling only. All five stages completed. Fresh-clone
validation finished at **2026-12-13 17:52:31 UTC**. Only
`sagl-poker-003` was changed. No live pilot was started or authorized.

- [Approved contract](https://github.com/dzambaladev/aiagents/blob/627525b52046d2dac717efd3d5989d1d43ef937e/sagl/POKER-003.md)
- [Preserved Claude reference](https://github.com/dzambaladev/aiagents/blob/c20607f21906165dd04b80a1f0a5e1b2c8108796/sagl/poker003/reference/play_live.py)
- [Accepted POKER-002 base](https://github.com/dzambaladev/aiagents/commit/7f44adb4078e08d34ff2953bdaa40c5b58735c1b)
- [Code diff](https://github.com/dzambaladev/aiagents/compare/c20607f21906165dd04b80a1f0a5e1b2c8108796...20b73471eec7dba49a2968f83da74e38a4d7913c)
- [Checkpoint log](CHECKPOINT.md) · [Operator guide](../../poker003/README.md)

| Stage | Implementation | Checkpoint | Passing tests |
| --- | --- | --- | ---: |
| P1 | [`969850418fe3`](https://github.com/dzambaladev/aiagents/commit/969850418fe37282fc996e3563a52433d8d732f5) | [`d20631564a94`](https://github.com/dzambaladev/aiagents/commit/d20631564a94237b26bfe7e60f98ca7c9ea089dc) | 73 |
| P2 | [`d1776e67111c`](https://github.com/dzambaladev/aiagents/commit/d1776e67111c5b2cadc4b9a5d9ddd1b034b6bfe8) | [`090882830ee0`](https://github.com/dzambaladev/aiagents/commit/090882830ee0469488bbc9d43b5ac8d1556afc8c) | 80 |
| P3 | [`e5179e9341c5`](https://github.com/dzambaladev/aiagents/commit/e5179e9341c5903f89db522a45d537fd7aa60926) | [`1d66e02f33d4`](https://github.com/dzambaladev/aiagents/commit/1d66e02f33d4b5e54c69e30b3c15af1cb6d7e7d2) | 86 |
| P4 | [`4ccc86b507e6`](https://github.com/dzambaladev/aiagents/commit/4ccc86b507e6f50fe6b14db98ef1c70947ec0771) | [`be21f21e4b98`](https://github.com/dzambaladev/aiagents/commit/be21f21e4b984938bbd6b07bcfebed6327da60e1) | 90 |
| P5 | [`20b73471eec7`](https://github.com/dzambaladev/aiagents/commit/20b73471eec7dba49a2968f83da74e38a4d7913c) | [P5 checkpoint](CHECKPOINT.md#p5--pass) | 92 |

## Reproduce

```sh
git clone --branch sagl-poker-003 --single-branch https://github.com/dzambaladev/aiagents.git
cd aiagents
git checkout --detach 20b73471eec7dba49a2968f83da74e38a4d7913c
git diff --check c20607f21906165dd04b80a1f0a5e1b2c8108796..HEAD
git diff --exit-code c20607f21906165dd04b80a1f0a5e1b2c8108796 HEAD -- sagl/POKER-003.md sagl/poker003/reference
cd sagl
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover
PYTHONDONTWRITEBYTECODE=1 python3 -m poker003.acceptance
```

Python 3.12.16, SQLite 3.53.1. **92 tests passed in 2.304 s**:
71 inherited and 21 added; no failures or skips. The fresh checkout
remained clean. The code diff changed no files outside the approved
paths and preserved both prior versions including their remote branch
heads, the reference script, the contract and `main`.

## Observed CLI acceptance

- Five consecutive settled hands; four scripted participants in one
  session. Three CLI invocations, with two actual subprocess terminations:
  after one feedback display before acknowledgment and during the
  second hand after a committed action. Resume recovered the identical
  feedback and identical still-pending turn respectively. No sixth deal.
- 64 participant decisions and one explicit operator timeout (check);
  five start and five settlement commands, 75 committed game operations.
  The malformed paste and stale duplicate were rejected without advancing
  the turn, and the fenced reply with trailing prose was accepted.
- 20 addressed feedback messages were acknowledged; one pending message
  was redisplayed with the same ID, for 21 displays total. No repeated
  payout or move. All five hands reached showdown after one scripted
  player folded in each hand. Verified each addressed view/feedback
  against its seat, and verified folded opponents' cards were absent
  from the public showdown cards.
- Chip total 800 → 800; in-hand stacks plus contributions and settled
  stacks reconciled. The private synthetic log contained 68 request rows,
  67 input rows, 67 validation rows, 21 feedback displays and 20 acknowledgments.
- The development and fresh-clone count JSON matched byte for byte:
  SHA-256 `f9521c341120281cc6eea975f5b3e53f93245da222dfc6c8bc95c47d84fb4028`.
  Deals need not match; this is a count summary, not a deck fingerprint.

## Limits and stop condition

The terminal operator must keep the two SQLite DBs and journal files
private and together, copy to separate chats only if the owner later
approves a live pilot, and confirm feedback manually by ID. Acknowledgment
does not prove receipt in a chat; a crash before acknowledgment may
require checking what was already sent. A crash before the paste is
completed and journaled may lose that paste. Windows ACLs are the
operator's responsibility; Windows was not tested. One trusted local
writer, no log or DB encryption and no tamper-resistant external log.
No live models, browser automation, paid APIs, real money, inter-player
chat, AGM, deployment or real session artifacts. No blocking defect was
observed in the inherited engine.

P2, P3, P4 and P5 were verified finished and disabled. No next launch,
recurring schedule, merge or pilot.
