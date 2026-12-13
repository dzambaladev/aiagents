# POKER-003: operator-assisted virtual-chip play

This is an offline CLI. It does not connect to any model, browser or API.
Use only an operator-controlled, private folder outside the repository.

```sh
cd sagl
python3 play_live.py --db /path/to/private/table.db --players alice,bob,cara,dan --stack 200 --hands 5
python3 play_live.py --db /path/to/private/table.db --hands 5
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover
```

`--players` and `--stack` establish the table on creation. `--hands` is the
number of hands settled in this invocation, including one left open from an
earlier invocation. It is not a session-wide cap. Paste the addressed request
to the corresponding participant and bring back their JSON reply. `quit`
or EOF stops without a move. An operator can explicitly type `timeout` for
a legal check or fold. No manual pilot was conducted for this acceptance.

## Provenance

The starting CLI is Claude's supplied prototype, archived unmodified as
[`reference/play_live.py`](reference/play_live.py) in commit
[`c20607f`](https://github.com/dzambaladev/aiagents/commit/c20607f21906165dd04b80a1f0a5e1b2c8108796).
P1 promoted it to `sagl/play_live.py`, retaining the POKER-002 gateway and
SQLite game state. The legacy plaintext reply log was not carried into the
operator entry point. P1 has no structured evidence journal.
