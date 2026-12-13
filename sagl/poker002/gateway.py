"""Versioned offline agent I/O. Bindings are issued only by trusted code."""

from dataclasses import dataclass
import json
import re

from poker001.betting import Move
from poker001.protocol import ProtocolError
from .table import TableError, identifier

VERSION = 1
_FIELDS = {"version", "session_id", "hand_id", "turn_id", "request_id", "move"}
_MOVES = {m.value for m in Move}
_COUNTER = re.compile(r"(?:0|[1-9][0-9]{0,17})", re.ASCII)
# Deliberate allowlist; never serialize the whole trusted hand or event.
_PROJECTION = ("commitment", "seat", "own_cards", "board", "stacks", "contributions",
               "street_contributions", "street", "button", "actor", "turn_id", "folded",
               "active_seats", "legal_actions", "complete", "settlement")


class GatewayError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def encode(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _unique(pairs):
    obj = {}
    for key, val in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = val
    return obj


def _nonfinite(_):
    raise ValueError("non-finite number")


def decode_response(message):
    if type(message) is not str or not 1 <= len(message) <= 2048:
        raise GatewayError("malformed_response")
    try:
        data = json.loads(message, object_pairs_hook=_unique, parse_constant=_nonfinite)
    except (ValueError, RecursionError):
        raise GatewayError("malformed_response") from None
    if type(data) is not dict or not _FIELDS <= data.keys() <= _FIELDS | {"to"}:
        raise GatewayError("malformed_response")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise GatewayError("unsupported_version")
    if any(type(data[k]) is not str for k in _FIELDS - {"version"}):
        raise GatewayError("malformed_response")
    move = data["move"]
    sized = move in {"bet", "raise-to"}
    if move not in _MOVES or sized != ("to" in data) or (sized and type(data["to"]) is not int):
        raise GatewayError("malformed_response")
    return data


@dataclass(frozen=True)
class Binding:
    session_id: str
    hand_id: str
    seat: int
    participant: str


def _request_id(hand_id, turn_id, seat):
    prefix = hand_id + ":"
    if type(turn_id) is not str or not turn_id.startswith(prefix):
        raise GatewayError("stale_turn")
    counter = turn_id[len(prefix):]
    if _COUNTER.fullmatch(counter) is None:
        raise GatewayError("stale_turn")
    # Unique within a hand (the request identity is session + hand + turn).
    return f"g-{seat}-{counter}"


def _public_actions(protocol):
    actions = []
    for event in protocol.trusted_events:
        if event.kind not in {"action", "timeout", "disconnect_fallback"}:
            continue
        event_data = json.loads(event.details_json)
        decision = event_data["request"] if event.kind == "action" else event_data
        item = {"sequence": event.seq, "seat": event_data["seat"],
                "turn_id": decision["turn_id"], "move": decision["move"],
                "source": event.kind}
        if "to" in decision:
            item["to"] = decision["to"]
        actions.append(item)
    return actions


class Gateway:
    def __init__(self, table):
        self._table = table

    def bind(self, seat, participant):
        """Trusted operator associates a participant with their current hand."""
        table = self._table
        bind = Binding(table.session_id, table.hand_id, seat, participant)
        self._bound(bind)
        return bind

    def _bound(self, binding):
        table = self._table
        if (type(binding) is not Binding or binding.session_id != table.session_id or
                binding.hand_id != table.hand_id or table.hand is None):
            raise GatewayError("stale_binding")
        try:
            holder = table._occupant(binding.seat, binding.participant)
        except TableError:
            raise GatewayError("stale_binding") from None
        if not holder.connected or not table.hand.seated[binding.seat]:
            raise GatewayError("unavailable_seat")
        return table._active()

    def view(self, binding):
        protocol = self._bound(binding)
        raw = json.loads(protocol.player_view(binding.seat))
        return encode({"version": VERSION, "session_id": binding.session_id,
                       "hand_id": binding.hand_id,
                       "player": {key: raw[key] for key in _PROJECTION},
                       "public_actions": _public_actions(protocol)})

    def request(self, binding):
        view = json.loads(self.view(binding))
        actor, turn = view["player"]["actor"], view["player"]["turn_id"]
        if actor != binding.seat or turn is None:
            raise GatewayError("not_your_turn")
        return encode({**view, "turn_id": turn,
                       "request_id": _request_id(binding.hand_id, turn, binding.seat)})

    def respond(self, binding, message):
        data = decode_response(message)
        self._bound(binding)
        if (data["session_id"], data["hand_id"]) != (binding.session_id, binding.hand_id):
            raise GatewayError("stale_hand")
        rid = _request_id(binding.hand_id, data["turn_id"], binding.seat)
        if data["request_id"] != rid:
            raise GatewayError("request_mismatch")
        base_message = encode({k: v for k, v in data.items() if k not in {"session_id", "hand_id"}})
        try:
            receipt = self._table.submit(binding.seat, base_message)
        except ProtocolError:
            # Don't return trusted engine internals or treat errors as folds.
            raise GatewayError("decision_rejected") from None
        return encode({"version": VERSION, "session_id": binding.session_id,
                       "hand_id": binding.hand_id, "request_id": rid,
                       "first_event": receipt.first_event, "last_event": receipt.last_event,
                       "next_turn_id": receipt.next_turn_id, "complete": receipt.complete})

    def fallback(self, binding, turn_id, operation_id):
        """Explicit trusted timeout. Never triggered by a malformed response."""
        self._bound(binding)
        _request_id(binding.hand_id, turn_id, binding.seat)
        try:
            rid = "o-" + identifier(operation_id)
            return self._table.timeout(binding.seat, binding.participant, binding.hand_id, turn_id, rid)
        except (TableError, ProtocolError):
            raise GatewayError("fallback_rejected") from None
