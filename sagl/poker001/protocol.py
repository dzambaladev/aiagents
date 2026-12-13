"""In-process P3 protocol: player JSON and trusted operator/auditor paths.

Only player_view and an authenticated seat binding to submit are for a future
adapter. This offline module does not authenticate a network client or sandbox
arbitrary Python. The trusted controller owns the instance and audit permit.
"""

from dataclasses import asdict, dataclass
from hashlib import sha256
from hmac import compare_digest
import json
import re
from secrets import token_bytes
from typing import Iterable

from .betting import Hand, IllegalAction, Move, rotate_button, start_hand
from .core import Card, shuffled_deck


VERSION = 1
_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)


class ProtocolError(ValueError):
    """Rejected request: journal and game state stay unchanged."""


class ReplayError(ValueError):
    """Recorded evidence cannot be reproduced or verified."""


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _id(value, name: str) -> str:
    if type(value) is not str or _TOKEN.fullmatch(value) is None:
        raise ProtocolError(f"invalid {name}")
    return value


def _reject_constant(_):
    raise ProtocolError("non-finite number")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError("duplicate JSON key")
        result[key] = value
    return result


def _request(message: str) -> dict:
    if type(message) is not str or not 1 <= len(message) <= 2048:
        raise ProtocolError("request must be a bounded JSON string")
    try:
        data = json.loads(message, object_pairs_hook=_unique, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as e:
        raise ProtocolError("invalid request JSON") from e
    required = {"version", "request_id", "turn_id", "move"}
    if type(data) is not dict or not required <= data.keys() <= required | {"to"}:
        raise ProtocolError("invalid request fields")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ProtocolError("unsupported protocol version")
    _id(data["request_id"], "request ID")
    if type(data["turn_id"]) is not str:
        raise ProtocolError("invalid turn ID")
    if type(data["move"]) is not str or data["move"] not in tuple(m.value for m in Move):
        raise ProtocolError("invalid move")
    sized = data["move"] in (Move.BET, Move.RAISE_TO)
    if sized != ("to" in data) or (sized and type(data["to"]) is not int):
        raise ProtocolError("wrong amount field or type")
    return data


def _commit(hand_id: str, deck: tuple[str, ...], salt: bytes) -> str:
    # Domain separation and unambiguous encoding; include hand identity
    # and all cards including burns and undealt cards.
    msg = ("SAGL-POKER-DECK-V1\n" + _json([hand_id, salt.hex(), deck])).encode("ascii")
    return sha256(msg).hexdigest()


@dataclass(frozen=True, slots=True)
class Event:
    seq: int
    kind: str
    details_json: str
    state_sha256: str


@dataclass(frozen=True, slots=True)
class Receipt:
    first_event: int
    last_event: int
    next_turn_id: str | None
    complete: bool


@dataclass(frozen=True, slots=True)
class Continuation:
    stacks: tuple[int, ...]
    cash_outs: tuple[int, ...]
    button: int | None

    @property
    def can_continue(self) -> bool:
        return self.button is not None


class AuditPermit:
    """Opaque identity capability issued to the trusted operator at start."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class AuditBundle:
    hand_id: str
    salt_hex: str
    deck: tuple[str, ...]
    events: tuple[Event, ...]


class HandProtocol:
    """Mutable trusted coordinator around immutable betting.Hand states."""

    def __init__(
        self, hand: Hand, *, hand_id: str, initial: tuple[int, ...],
        deck: tuple[str, ...], salt: bytes, permit: AuditPermit,
    ):
        self._hand = hand
        self._hand_id = hand_id
        self._deck = deck
        self._salt = salt
        self._permit = permit
        self._commitment = _commit(hand_id, deck, salt)
        self._events: list[Event] = []
        self._seen: dict[str, tuple[str, Receipt]] = {}
        self._disconnected: set[int] = set()
        self._turn = 0
        self._record("start", {
            "version": VERSION, "hand_id": hand_id, "commitment": self.commitment,
            "stacks": initial, "button": hand.button, "small_blind": hand.small_blind,
            "big_blind": hand.big_blind,
        })

    @classmethod
    def start(
        cls, stacks: Iterable[int], *, hand_id: str, button: int, small_blind: int,
        big_blind: int, seed: int | None = None, deck: Iterable[Card] | None = None,
        salt: bytes | None = None,
    ) -> tuple["HandProtocol", AuditPermit]:
        _id(hand_id, "hand ID")
        if seed is not None and deck is not None:
            raise ProtocolError("choose seed or explicit deck")
        if salt is None:
            salt = token_bytes(32)
        if type(salt) is not bytes or not 16 <= len(salt) <= 64:
            raise ProtocolError("salt must be 16–64 bytes")
        # Explicit seeds are an offline reproducibility hook. By default
        # seed the existing shuffle using OS entropy; no seed is exported.
        if deck is None:
            cards = shuffled_deck(int.from_bytes(token_bytes(32), "big") if seed is None else seed)
        else:
            cards = tuple(deck)
        initial = tuple(stacks)
        hand = start_hand(initial, button=button, small_blind=small_blind,
                          big_blind=big_blind, deck=cards)
        permit = AuditPermit()
        return cls(hand, hand_id=hand_id, initial=initial, deck=tuple(map(str, cards)),
                   salt=salt, permit=permit), permit

    @property
    def commitment(self) -> str:
        return self._commitment

    @property
    def turn_id(self) -> str | None:
        return None if self._hand.actor is None else f"{self._hand_id}:{self._turn}"

    @property
    def trusted_hand(self) -> Hand:
        """Read-only state for the offline operator, never a player payload."""
        return self._hand

    @property
    def trusted_events(self) -> tuple[Event, ...]:
        """Append-only snapshots. Previously returned tuples cannot be changed."""
        return tuple(self._events)

    def _seat(self, seat: int) -> None:
        if type(seat) is not int or not 0 <= seat < len(self._hand.seated) or not self._hand.seated[seat]:
            raise ProtocolError("invalid seat for this hand")

    def player_view(self, seat: int) -> str:
        """JSON for this seat only. The caller must supply its trusted binding."""
        self._seat(seat)
        h = self._hand
        actions = None
        if seat == h.actor:
            legal = h.legal_actions()
            actions = {"moves": [m.value for m in legal.moves], "call_amount": legal.call_amount,
                       "bet_bounds": legal.bet_bounds, "raise_to_bounds": legal.raise_to_bounds,
                       "all_in_to": legal.all_in_to}
        result = None
        if h.settlement is not None:
            st = h.settlement
            result = {"refunds": st.refunds, "payouts": st.payouts}
        return _json({
            "version": VERSION, "hand_id": self._hand_id, "commitment": self.commitment,
            "seat": seat, "own_cards": tuple(map(str, h.hole_cards(seat))),
            "board": tuple(map(str, h.board)), "stacks": h.stacks,
            "contributions": h.contributions, "street_contributions": h.street_contributions,
            "street": h.street.value, "button": h.button, "actor": h.actor,
            "turn_id": self.turn_id, "folded": h.folded, "active_seats": h.seated,
            "legal_actions": actions, "complete": h.complete, "settlement": result,
        })

    def _fingerprint(self) -> str:
        h = self._hand
        snapshot = {
            "turn_id": self.turn_id, "button": h.button, "street": h.street.value,
            "board": tuple(map(str, h.board)), "stacks": h.stacks, "actor": h.actor,
            "seated": h.seated, "folded": h.folded, "contributions": h.contributions,
            "street_contributions": h.street_contributions, "price": h.current_bet,
            "last_full_raise": h.last_full_raise, "acted_at": h.acted_at,
            "disconnected": sorted(self._disconnected), "turns_consumed": self._turn,
            "settlement": asdict(h.settlement) if h.settlement is not None else None,
        }
        return sha256(_json(snapshot).encode("ascii")).hexdigest()

    def _record(self, kind: str, details: dict) -> None:
        self._hand.assert_invariants()
        self._events.append(Event(len(self._events), kind, _json(details), self._fingerprint()))

    def _check_turn(self, seat: int, turn_id: str) -> None:
        if type(turn_id) is not str or seat != self._hand.actor or turn_id != self.turn_id:
            raise ProtocolError("wrong seat or stale turn")

    def _fallback(self) -> str:
        return "check" if Move.CHECK in self._hand.legal_actions().moves else "fold"

    def _apply(self, seat: int, move: str, to: int | None = None) -> None:
        try:
            new = self._hand.act(seat, move, to)
        except IllegalAction as e:
            raise ProtocolError(str(e)) from e
        self._hand = new
        self._turn += 1

    def _drive_disconnected(self) -> None:
        while self._hand.actor in self._disconnected:
            seat, turn, move = self._hand.actor, self.turn_id, self._fallback()
            self._apply(seat, move)
            self._record("disconnect_fallback", {"seat": seat, "turn_id": turn, "move": move})

    def _perform(self, kind: str, seat: int, data: dict) -> Receipt:
        self._seat(seat)
        rid = _id(data["request_id"], "request ID")
        signature = _json([kind, seat, data])
        if rid in self._seen:
            sig, previous = self._seen[rid]
            if sig != signature:
                raise ProtocolError("request ID reused with different content")
            return previous
        first = len(self._events)
        if kind == "action":
            if seat in self._disconnected:
                raise ProtocolError("disconnected seat")
            self._check_turn(seat, data["turn_id"])
            self._apply(seat, data["move"], data.get("to"))
            self._record(kind, {"seat": seat, "request": data})
        elif kind == "timeout":
            self._check_turn(seat, data["turn_id"])
            move = self._fallback()
            self._apply(seat, move)
            self._record(kind, {"seat": seat, **data, "move": move})
        elif kind == "disconnect":
            if self._hand.complete:
                raise ProtocolError("disconnect not accepted")
            if seat in self._disconnected:
                raise ProtocolError("seat already disconnected")
            self._disconnected.add(seat)
            self._record(kind, {"seat": seat, **data})
        else:
            raise AssertionError("unknown internal event kind")
        self._drive_disconnected()
        receipt = Receipt(first, len(self._events) - 1, self.turn_id, self._hand.complete)
        self._seen[rid] = (signature, receipt)
        return receipt

    def submit(self, seat: int, message: str) -> Receipt:
        """Accept a player command from the seat bound by the trusted caller."""
        return self._perform("action", seat, _request(message))

    def timeout(self, seat: int, turn_id: str, request_id: str) -> Receipt:
        """Trusted operator reports an actual provider/turn timeout."""
        if type(turn_id) is not str:
            raise ProtocolError("invalid turn ID")
        return self._perform("timeout", seat, {"turn_id": turn_id, "request_id": request_id})

    def disconnect(self, seat: int, request_id: str) -> Receipt:
        """Trusted operator reports departure. Seat stays in this hand."""
        return self._perform("disconnect", seat, {"request_id": request_id})

    def continuation(self) -> Continuation:
        """Only between hands; operator carries cash-outs in table accounting."""
        if not self._hand.complete:
            raise ProtocolError("hand in progress")
        stacks = self._hand.stacks
        cash_outs = tuple(x if i in self._disconnected else 0 for i, x in enumerate(stacks))
        remaining = tuple(x - y for x, y in zip(stacks, cash_outs))
        return Continuation(remaining, cash_outs, rotate_button(self._hand.button, remaining))

    def audit_reveal(self, permit: AuditPermit) -> AuditBundle:
        if permit is not self._permit or not self._hand.complete:
            raise PermissionError("audit reveal requires this hand's permit and a completed hand")
        return AuditBundle(self._hand_id, self._salt.hex(), self._deck, self.trusted_events)


def replay(bundle: AuditBundle, *, expected_commitment: str) -> HandProtocol:
    """Replay from external evidence. Compare to a commitment saved before play."""
    try:
        if (not isinstance(bundle, AuditBundle) or not bundle.events
                or type(expected_commitment) is not str):
            raise ReplayError("missing audit evidence")
        salt = bytes.fromhex(bundle.salt_hex)
        if not compare_digest(_commit(bundle.hand_id, bundle.deck, salt), expected_commitment):
            raise ReplayError("commitment mismatch")
        config = json.loads(bundle.events[0].details_json)
        sim, _ = HandProtocol.start(config["stacks"], hand_id=bundle.hand_id, button=config["button"],
                                    small_blind=config["small_blind"], big_blind=config["big_blind"],
                                    deck=tuple(Card.parse(c) for c in bundle.deck), salt=salt)
        if bundle.events[0] != sim.trusted_events[0]:
            raise ReplayError("start event differs")
        idx = 1
        while idx < len(bundle.events):
            event = bundle.events[idx]
            data = json.loads(event.details_json)
            if event.kind == "action":
                receipt = sim.submit(data["seat"], _json(data["request"]))
            elif event.kind == "timeout":
                receipt = sim.timeout(data["seat"], data["turn_id"], data["request_id"])
            elif event.kind == "disconnect":
                receipt = sim.disconnect(data["seat"], data["request_id"])
            else:
                raise ReplayError("unexpected journal event")
            if receipt.first_event != idx:
                raise ReplayError("duplicate or misplaced journal operation")
            end = receipt.last_event + 1
            if sim._events[idx:end] != list(bundle.events[idx:end]):
                raise ReplayError("operation or derived state differs")
            idx = end
        if not sim.trusted_hand.complete:
            raise ReplayError("journal ends before settlement")
        return sim
    except ReplayError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError) as e:
        raise ReplayError("invalid audit evidence") from e
