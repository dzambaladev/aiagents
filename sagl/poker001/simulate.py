"""Repeatable offline integration runner for the SAGL virtual-chip engine."""

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from random import Random
import sys
from typing import Protocol

from .betting import Street
from .protocol import AuditPermit, HandProtocol, ProtocolError, ReplayError, VERSION, replay

_ACTION_LIMIT = 512
_MODES = ("scripted", "random", "mixed")


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _seed(seed: int, fixture: int, name: str) -> bytes:
    return sha256(f"SAGL-POKER-SIM-V1:{seed}:{fixture}:{name}".encode("ascii")).digest()


class Bot(Protocol):
    """Integration boundary: give a bot only the actor's parsed player view."""

    def choose(self, view: dict) -> tuple[str, int | None]:
        ...


class ScriptedBot:
    def choose(self, view: dict) -> tuple[str, int | None]:
        moves = view["legal_actions"]["moves"]
        return next(move for move in ("check", "call", "fold") if move in moves), None


@dataclass(slots=True)
class RandomBot:
    rng: Random

    def choose(self, view: dict) -> tuple[str, int | None]:
        legal = view["legal_actions"]
        move = self.rng.choice(legal["moves"])
        if move == "bet":
            return move, self.rng.randint(*legal["bet_bounds"])
        if move == "raise-to":
            return move, self.rng.randint(*legal["raise_to_bounds"])
        return move, None


@dataclass(frozen=True, slots=True)
class HandSummary:
    actions: tuple[tuple[str, int], ...]
    events: int
    showdown: bool
    side_pots: int
    split_pots: int
    odd_chip_pots: int
    refunded: bool
    digest: str


def run_hand(session: HandProtocol, permit: AuditPermit, bots: tuple[Bot, ...]) -> HandSummary:
    """Drive one trusted session through player JSON, then audit the result."""
    if len(bots) != len(session.trusted_hand.stacks):
        raise ValueError("one bot per seat slot is required")
    commitment_seen_before_actions = session.commitment
    counts: Counter[str] = Counter()
    steps = 0
    session.trusted_hand.assert_invariants()
    while not session.trusted_hand.complete:
        if steps >= _ACTION_LIMIT:
            raise AssertionError("action watchdog exceeded")
        seat = session.trusted_hand.actor
        if seat is None:
            raise AssertionError("nonterminal hand has no actor")
        view = json.loads(session.player_view(seat))
        if (view["seat"] != seat or view["actor"] != seat or view["turn_id"] != session.turn_id
                or view["commitment"] != commitment_seen_before_actions or not view["legal_actions"]):
            raise AssertionError("player view disagrees with the turn")
        # Preserve envelope fields before invoking the bot. It gets only this
        # fresh projection, no Hand instance, audit permit, deck or journal.
        turn = view["turn_id"]
        move, amount = bots[seat].choose(view)
        request = {"version": VERSION, "request_id": f"sim-{steps}", "turn_id": turn, "move": move}
        if amount is not None:
            request["to"] = amount
        session.submit(seat, _json(request))
        counts[move] += 1
        steps += 1
        session.trusted_hand.assert_invariants()

    hand = session.trusted_hand
    settlement = hand.settlement
    if settlement is None:
        raise AssertionError("missing terminal settlement")
    continuation = session.continuation()
    if sum(continuation.stacks) + sum(continuation.cash_outs) != hand.initial_total:
        raise AssertionError("between-hand chip accounting changed")
    evidence = session.audit_reveal(permit)
    reproduced = replay(evidence, expected_commitment=commitment_seen_before_actions)
    if (reproduced.trusted_hand != hand or reproduced.trusted_events != session.trusted_events
            or reproduced.continuation() != continuation):
        raise AssertionError("replay differs")
    # Only the final digest leaves the trusted boundary, not event transcripts.
    digest = sha256(_json([asdict(e) for e in session.trusted_events]).encode("ascii")).hexdigest()
    return HandSummary(
        actions=tuple(sorted(counts.items())), events=len(evidence.events),
        showdown=hand.street == Street.SHOWDOWN,
        side_pots=max(0, len(settlement.pots) - 1),
        split_pots=sum(len(p.winners) > 1 for p in settlement.pots),
        odd_chip_pots=sum(p.amount % len(p.winners) != 0 for p in settlement.pots),
        refunded=any(settlement.refunds), digest=digest,
    )


def simulate(hands: int, seed: int, mode: str = "mixed") -> dict:
    if type(hands) is not int or not 1 <= hands <= 1_000_000:
        raise ValueError("hands must be an integer in 1..1000000")
    if type(seed) is not int or mode not in _MODES:
        raise ValueError("invalid seed or bot mode")
    per_size = {str(n): 0 for n in range(2, 7)}
    counts: Counter[str] = Counter()
    digest = sha256()
    totals = Counter()
    for index in range(hands):
        n = 2 + index % 5
        fixture = Random(int.from_bytes(_seed(seed, index, "fixture"), "big"))
        stacks = tuple(fixture.randint(1, 250) for _ in range(n))
        bots = tuple(
            ScriptedBot() if mode == "scripted" or (mode == "mixed" and (index+seat) % 3 == 0)
            else RandomBot(Random(int.from_bytes(_seed(seed, index, f"bot-{seat}"), "big"))) for seat in range(n)
        )
        try:
            session, permit = HandProtocol.start(
                stacks, hand_id=f"simulation-{index}", button=(index//5) % n,
                small_blind=5, big_blind=10,
                seed=int.from_bytes(_seed(seed, index, "deck"), "big"),
                salt=_seed(seed, index, "test-salt"),
            )
            result = run_hand(session, permit, bots)
        except (AssertionError, ProtocolError, ReplayError) as e:
            raise RuntimeError(f"fixture {index} ({n} seats, seed {seed}, mode {mode}): {e}") from e
        per_size[str(n)] += 1
        counts.update(dict(result.actions))
        totals["events"] += result.events
        totals["showdowns"] += result.showdown
        totals["side_pots"] += result.side_pots
        totals["split_pots"] += result.split_pots
        totals["odd_chip_pots"] += result.odd_chip_pots
        totals["refund_hands"] += result.refunded
        digest.update(bytes.fromhex(result.digest))
    return {
        "version": 1, "seed": seed, "mode": mode, "hands": sum(per_size.values()),
        "by_seats": per_size, "actions": sum(counts.values()), "action_counts": dict(counts),
        "verified_replays": sum(per_size.values()), "events": totals["events"],
        "showdowns": totals["showdowns"], "fold_finishes": hands - totals["showdowns"],
        "side_pots": totals["side_pots"], "split_pots": totals["split_pots"],
        "odd_chip_pots": totals["odd_chip_pots"], "refund_hands": totals["refund_hands"],
        "errors": 0, "fingerprint_sha256": digest.hexdigest(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hands", type=int, default=1000, help="number of independent fixtures")
    parser.add_argument("--seed", type=int, default=20261213, help="synthetic master seed")
    parser.add_argument("--mode", choices=_MODES, default="mixed", help="legal-action bot mix")
    args = parser.parse_args(argv)
    try:
        summary = simulate(args.hands, args.seed, args.mode)
    except ValueError as e:
        parser.error(str(e))
    except RuntimeError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    print(_json(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
