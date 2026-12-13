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
