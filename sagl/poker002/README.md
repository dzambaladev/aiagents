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
