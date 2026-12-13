# POKER-002: offline SAGL table

Run from `sagl/` with Python 3.11+ and the standard library. There are no
network calls, live agents, real money or external dependencies.

## Agent interface (v1)

A trusted operator owns the table, creates a new binding for each hand and
passes the resulting JSON string to a bot or human. The caller must never
accept a seat, participant, binding, or operator object from player JSON.

```python
from poker002.table import Table
from poker002.gateway import Gateway

table = Table("example", (("alice", 20), ("bob", 20)))
table.start(seed=17)  # deterministic fixture only
gateway = Gateway(table)
alice = gateway.bind(0, "alice")
print(gateway.request(alice))
reply = '{"version":1,"session_id":"example","hand_id":"example-1","turn_id":"example-1:0","request_id":"g-0-0","move":"call"}'
print(gateway.respond(alice, reply))
```

Copy the request's session, hand, turn and request IDs unchanged. Include an
integer `to` only for `bet` or `raise-to` (total street amount). The view
contains only the authorized player's own private cards, board, allowed moves
and public action history. It contains no deal seed, deck, salt, audit permit,
or other player's unshown cards. The request is stable for a given turn; retry
of the same accepted response returns the same receipt during that hand.
A conflicting retry, stale binding, wrong turn or malformed response raises
`GatewayError` and does not count as a decision. An operator can separately
call `gateway.fallback(binding, turn_id, operation_id)` on timeout; it checks
when legal and folds otherwise. Disconnect also uses the base engine's fallback
but carries a distinct reason and reserves the seat until between-hand
reconnect or explicit leave. The gateway is not an authentication boundary
against arbitrary code running in the trusted Python process.

## Durable local sessions (v1)

`StoredTable.create(path, session_id, players, ...)` creates a new local SQLite
file. `StoredTable.open(path)` restores the committed position. Both are
context managers. Do not mix direct mutations of `Table` with this wrapper.

Use the wrapper's `start(operation_id)`, lifecycle methods, `disconnect`,
`fallback`, and `settle(operation_id, hand_id)`. Use its `bind`, `request`,
`view` and `respond` for the same gateway JSON; responses, including retries,
must be paired with the original operator-issued binding. Use a distinct
operator operation ID for every new transition and reuse it only for a retry
with exactly the same input. A committed response or settlement can be retried
even after settlement; it returns the original receipt without another effect.
Wrong responses do not become decisions. Do not export rejected raw messages
as public actions. Between hands, a disconnected player's reserved stack is
parked until reconnect or cash-out and remains included in the ledger.

Start atomically commits the commitment, restricted deal, and snapshot
before returning or producing the first request. The versioned audit-only
deal table contains the deck and salt; general journal events do not contain
these values. Recovery checks the SQLite database, replays authorized
committed commands in order through POKER-001, verifies commitments, receipts,
event digests and the snapshot, and does not request agent responses again.
This handles an unfinished hand even though the POKER-001 public audit helper
deliberately only reveals completed hands.

Use one trusted writer and protect the **whole DB and its journal files** with
local access controls. Table separation is not encryption, SQL authorization,
or an isolation boundary for untrusted code. Do not hand the DB, digest chain,
operator bindings or in-process objects to players. Digests detect inconsistent
or accidental edits, not a privileged replacement or rollback of a coherent
database. This prototype replays the full journal from the start; it does not
compact it or claim an independent engine verifier. Durability relies on
SQLite and the local filesystem honoring commit/sync. Seed and salt overrides
are deterministic fixture hooks, not defaults for ordinary play.

## Reproduce acceptance

From a checkout of the tested commit, run from `sagl/`:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover
PYTHONDONTWRITEBYTECODE=1 python3 -m poker002.acceptance --hands-per-session 100
PYTHONDONTWRITEBYTECODE=1 python3 -m poker002.acceptance --manual-demo
```

The acceptance CLI compares a continuously open DB with a restarted DB for
each of five table sizes and two seeds. A session carries player balances
between hands. The scripted policy buys back in for 40 virtual chips only
at zero balance, and deliberately exercises seats leaving/rejoining, offline
fallback, and reconnect. The CLI verifies card/chip invariants, per-hand
state/journal equality, interrupted transaction recovery and identical retry
receipts. SQLite files go to a temporary directory, not the repository.
The two modes use the same deals and bot choices; matching runs are a
reproducibility check, not independent trials or evidence of agent learning.
