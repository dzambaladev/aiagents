"""Deterministic offline POKER-002 acceptance, not a behavioral experiment."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from .gateway import encode
from .storage import StoredTable

SEEDS = (20261213, 20261214)
BUY_IN = 40


def require(condition, note):
    if not condition:
        raise AssertionError(note)


def scripted_bot(request, rng):
    """Only this seat's versioned JSON goes to the policy."""
    legal = request["player"]["legal_actions"]
    moves = legal["moves"]
    candidates = [m for m in ("check", "call", "fold", "bet", "raise-to", "all-in") if m in moves]
    weights = {"check": 9, "call": 9, "fold": 3, "bet": 4, "raise-to": 4, "all-in": 2}
    move = rng.choices(candidates, [weights[m] for m in candidates])[0]
    keys = ("version", "session_id", "hand_id", "turn_id", "request_id")
    data = {**{key: request[key] for key in keys}, "move": move}
    if move in {"bet", "raise-to"}:
        low, high = legal["bet_bounds" if move == "bet" else "raise_to_bounds"]
        data["to"] = rng.choice((low, (low + high) // 2, high))
    return encode(data)


class Interrupted(RuntimeError):
    pass


def fail_response(kind):
    require(kind == "response", "wrong interruption boundary")
    raise Interrupted("response transaction did not commit")


def _trace(path, seats, seed, hands, restoring):
    rng = Random(seed * 100 + seats)
    counts, sizes, restarts = Counter(), Counter(), Counter()
    total = seats * BUY_IN
    previous = None
    trace = []
    session = f"s{seats}-{seed}"
    s = StoredTable.create(path, session, tuple((f"p{i}", BUY_IN) for i in range(seats)))

    def check():
        t = s.trusted_table
        t.assert_invariants()
        parked = sum(x.stack for i, x in enumerate(t.seats)
                     if x and t.hand is not None and not t.hand.seated[i])
        owned = (sum(x.stack for x in t.seats if x) if t.hand is None else
                 sum(t.hand.stacks) + sum(t.hand.contributions) + parked)
        require(total == owned == sum(e.chips for e in t.ledger), "external chip total mismatch")

    def reopen(kind, hook=None):
        old = s.trusted_fingerprint, s.trusted_sequence
        s.close()
        nxt = StoredTable.open(path, before_commit=hook)
        require(old == (nxt.trusted_fingerprint, nxt.trusted_sequence), "restore differs")
        restarts[kind] += 1
        return nxt

    try:
        check()
        for n in range(1, hands + 1):
            t = s.trusted_table
            # Exercise a free slot for one hand on 3+ seats rather than
            # resetting all stacks. Keep the minimum-funded HU case playable.
            if n % 35 == 12:
                seat = seats - 1
                total -= s.leave(f"leave-{n}", seat, t.seats[seat].participant)
                counts["leaves"] += 1
                check()
                if seats == 2:
                    s.join(f"join-{n}", seat, f"j{n}", BUY_IN)
                    counts["joins"] += 1
                    total += BUY_IN
                    check()
            if n % 35 == 13 and seats > 2:
                s.join(f"join-{n}", seats - 1, f"j{n}", BUY_IN)
                counts["joins"] += 1
                total += BUY_IN
                check()
            for i, occupant in enumerate(t.seats):
                if occupant and occupant.stack == 0:
                    s.rebuy(f"rebuy-{n}-{i}", i, occupant.participant, BUY_IN)
                    counts["rebuys"] += 1
                    total += BUY_IN
                    check()

            deck_seed = rng.getrandbits(64)
            salt = sha256(f"acceptance:{session}:{n}".encode("ascii")).digest()
            start = s.start(f"start-{n}", seed=deck_seed, salt=salt)
            check()
            hand_id, commitment = start["hand_id"], start["commitment"]
            require(hand_id == f"{session}-{n}", "hand ID skipped/reused")
            funded = t.hand.seated
            size = sum(funded)
            sizes[size] += 1
            expected = next(i % seats for i in range(
                0 if previous is None else previous + 1, 2 * seats + 1) if funded[i % seats])
            require(t.hand.button == expected, "button did not rotate")
            previous = expected

            disconnected = None
            if n % 23 == 9 and t.hand.actor is not None and size >= 3:
                i = t.hand.actor
                disconnected = (i, t.seats[i].participant)
                s.disconnect(f"down-{n}", s.bind(*disconnected))
                counts["disconnects"] += 1
                check()

            j = 0
            while s.trusted_table.hand.actor is not None:
                t = s.trusted_table
                seat = t.hand.actor
                bound = s.bind(seat, t.seats[seat].participant)
                raw = s.request(bound)
                req = json.loads(raw)
                require(req["player"]["commitment"] == commitment, "public deal changed")

                if n % 17 == 7 and j == 1:
                    s.fallback(f"timeout-{n}", bound, req["turn_id"])
                    counts["timeouts"] += 1
                else:
                    msg = scripted_bot(req, rng)
                    if restoring and n % 41 == 3 and j == 0:
                        s = reopen("midhand_before_commit", fail_response)
                        try:
                            s.respond(bound, msg)
                        except Interrupted:
                            pass
                        else:
                            raise AssertionError("expected rollback")
                        s = reopen("midhand_after_rollback")
                        require(s.request(bound) == raw, "rollback changed pending decision")
                    ack = s.respond(bound, msg)
                    counts["agent_decisions"] += 1
                    if restoring and n % 37 == 2 and j == 0:
                        # Discard the caller's result, reopen and resend.
                        s = reopen("midhand_or_terminal_after_commit")
                        seq = s.trusted_sequence
                        require(s.respond(bound, msg) == ack and s.trusted_sequence == seq,
                                "retry reapplied a committed move")
                        restarts["duplicate_moves_checked"] += 1
                check()
                j += 1
                require(j <= 256, "unexpectedly long hand")

            t = s.trusted_table
            require(t.hand.complete, "hand missing settlement")
            for event in t._active().trusted_events[1:]:
                counts["event_" + event.kind] += 1
            counts["showdowns" if t.hand.street == "showdown" else "folds"] += 1
            stacks = t.hand.stacks
            payout = s.settle(f"pay-{n}", hand_id)
            check()
            require(tuple(x.stack if x else 0 for x in t.seats) == stacks, "wrong carried stacks")
            counts["completed_hands"] += 1

            if restoring and n % 31 == 5:
                s = reopen("between_hands")
                seq = s.trusted_sequence
                require(s.settle(f"pay-{n}", hand_id) == payout and s.trusted_sequence == seq,
                        "retry reapplied a payout")
                restarts["duplicate_settlements_checked"] += 1
                check()
            if disconnected is not None:
                s.reconnect(f"up-{n}", *disconnected)
                counts["reconnects"] += 1
                check()
            trace.append((s.trusted_fingerprint, s.trusted_sequence))
        check()
        counts["committed_ops"] = s.trusted_sequence
        return {"session": session, "seed": seed, "seats": seats,
                "counts": counts, "actual_seats": sizes,
                "final_stacks": [x.stack if x else None for x in s.trusted_table.seats],
                "chip_total": total, "trace": trace}, restarts
    finally:
        s.close()


def run(hands_per_session):
    summary, sizes, restarts, fingerprints = Counter(), Counter(), Counter(), []
    pairs = []
    with TemporaryDirectory(prefix="poker002-acceptance-") as folder:
        path = Path(folder)
        for seed in SEEDS:
            for seats in range(2, 7):
                clean, _ = _trace(path / f"a-{seed}-{seats}.db", seats, seed,
                                  hands_per_session, False)
                restored, interruption = _trace(path / f"b-{seed}-{seats}.db", seats, seed,
                                                 hands_per_session, True)
                require(clean == restored, f"restore divergence at {seed}/{seats}")
                summary.update(clean["counts"])
                sizes.update(clean["actual_seats"])
                restarts.update(interruption)
                pair_hash = sha256(encode(clean).encode("ascii")).hexdigest()
                fingerprints.append(pair_hash)
                pairs.append({"session": clean["session"], "seats": seats, "seed": seed,
                              "hands": clean["counts"]["completed_hands"],
                              "ops": clean["counts"]["committed_ops"],
                              "fingerprint": pair_hash})
    return {"sessions_per_mode": len(pairs), "seeds": SEEDS,
            "counts_per_mode": summary, "actual_seats_per_mode": dict(sorted(sizes.items())),
            "restore_checks": restarts, "mismatches": 0, "pairs": pairs,
            "fingerprint_each_mode": sha256(encode(fingerprints).encode("ascii")).hexdigest()}


def manual_demo():
    """Fixture is a literal hand-written player response, not generated by a bot."""
    with TemporaryDirectory(prefix="poker002-manual-") as folder:
        path = Path(folder) / "manual.db"
        with StoredTable.create(path, "demo", (("alice", 20), ("bob", 20))) as table:
            table.start("deal", seed=17, salt=b"deterministic demo salt v1")
            binding = table.bind(0, "alice")
            request = json.loads(table.request(binding))
            literal = ('{"version":1,"session_id":"demo","hand_id":"demo-1",'
                       '"turn_id":"demo-1:0","request_id":"g-0-0","move":"fold"}')
            receipt = json.loads(table.respond(binding, literal))
            settlement = table.settle("payout", "demo-1")
            balances = [s.stack for s in table.trusted_table.seats]
        with StoredTable.open(path) as restored:
            require(json.loads(restored.respond(binding, literal)) == receipt, "manual retry changed")
            require([s.stack for s in restored.trusted_table.seats] == balances, "manual ledger changed")
        return {"request": request, "manual_response": json.loads(literal), "receipt": receipt,
                "settlement": settlement, "balances": balances}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--hands-per-session", type=int, default=100)
    p.add_argument("--manual-demo", action="store_true")
    args = p.parse_args()
    if args.hands_per_session < 1:
        p.error("--hands-per-session must be positive")
    result = manual_demo() if args.manual_demo else run(args.hands_per_session)
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
