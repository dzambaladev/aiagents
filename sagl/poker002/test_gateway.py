import json
import unittest

from poker002.gateway import Gateway, GatewayError, encode
from poker002.table import Table


def response(request, move="call", **extra):
    return {**{k: request[k] for k in ("version", "session_id", "hand_id", "turn_id", "request_id")},
            "move": move, **extra}


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.t = Table("gw", (("alice", 30), ("bob", 30)))
        self.t.start(seed=30, salt=b"S" * 32)
        self.g = Gateway(self.t)
        self.a = self.g.bind(0, "alice")
        self.b = self.g.bind(1, "bob")

    def test_exact_projection_and_public_actions(self):
        req = json.loads(self.g.request(self.a))
        other = json.loads(self.g.view(self.b))
        self.assertEqual(req["player"]["own_cards"], list(map(str, self.t.hand.hole_cards(0))))
        self.assertEqual(other["player"]["own_cards"], list(map(str, self.t.hand.hole_cards(1))))
        self.assertIsNone(other["player"]["legal_actions"])
        self.assertEqual(req["public_actions"], [])
        self.assertEqual(req["player"]["commitment"], self.t._active().commitment)
        self.assertEqual(set(req), {"version", "session_id", "hand_id", "turn_id", "request_id",
                                    "player", "public_actions"})
        self.assertEqual(set(req["player"]), {"commitment", "seat", "own_cards", "board", "stacks",
                         "contributions", "street_contributions", "street", "button", "actor",
                         "turn_id", "folded", "active_seats", "legal_actions", "complete", "settlement"})
        with self.assertRaises(GatewayError):
            self.g.bind(0, "bob")
        with self.assertRaises(GatewayError):
            self.g.request(self.b)
        with self.assertRaises(GatewayError):
            self.g.respond(self.b, encode(response(req)))
        self.g.respond(self.a, encode(response(req)))
        rival = json.loads(self.g.request(self.b))
        self.assertEqual(rival["public_actions"], [{"sequence": 1, "seat": 0,
                         "turn_id": req["turn_id"], "move": "call", "source": "action"}])
        for card in req["player"]["own_cards"]:
            self.assertNotIn(card, json.dumps(rival["player"]["own_cards"] + rival["player"]["board"]))

    def test_strict_input_and_error_does_not_play(self):
        req = json.loads(self.g.request(self.a))
        good = response(req)
        malformed = [[], "null", "[1]", '{"version":1,"version":1}', '{"move":NaN}',
                     "[" * 1000 + "]" * 1000,
                     *(encode(good | extra) for extra in (
                         {"version": True}, {"seat": 1}, {"move": []}, {"to": 0},
                         {"move": "raise-to", "to": True}, {"request_id": "other"},
                         {"session_id": "old"}, {"turn_id": "gw-0:0"},
                         {"turn_id": "gw-1:1", "request_id": "g-0-1"},
                         {"move": "check"},
                     ))]
        before = self.t._active().trusted_events
        for value in malformed:
            with self.subTest(value=str(value)[:80]):
                with self.assertRaises(GatewayError):
                    self.g.respond(self.a, value)
                self.assertEqual(self.t._active().trusted_events, before)

    def test_idempotency_and_conflict(self):
        req = json.loads(self.g.request(self.a))
        self.assertEqual(self.g.request(self.a), self.g.request(self.a))
        data = response(req)
        first = self.g.respond(self.a, encode(data))
        self.assertEqual(first, self.g.respond(self.a, json.dumps(data, indent=1)))
        self.assertEqual(len(self.t._active().trusted_events), 2)
        with self.assertRaises(GatewayError):
            self.g.respond(self.a, encode(data | {"move": "fold"}))
        self.assertEqual(len(self.t._active().trusted_events), 2)
        turn = json.loads(self.g.request(self.b))["turn_id"]
        self.g.fallback(self.b, turn, "late")
        event = json.loads(self.g.view(self.a))["public_actions"][-1]
        self.assertEqual((event["source"], event["move"]), ("timeout", "check"))
        with self.assertRaises(GatewayError):
            self.g.fallback(self.b, turn, "different-operation")

    def test_stale_binding_and_timeout_fold(self):
        req = json.loads(self.g.request(self.a))
        self.g.fallback(self.a, req["turn_id"], "late")
        self.assertEqual(json.loads(self.g.view(self.a))["public_actions"][-1]["move"], "fold")
        self.t.settle(self.t.hand_id)
        self.t.start(seed=31)
        a2 = self.g.bind(0, "alice")
        with self.assertRaises(GatewayError):
            self.g.view(self.a)
        with self.assertRaises(GatewayError):
            self.g.respond(a2, encode(response(req)))

    def test_raise_to_action_and_public_amount(self):
        req = json.loads(self.g.request(self.a))
        low = req["player"]["legal_actions"]["raise_to_bounds"][0]
        self.g.respond(self.a, encode(response(req, "raise-to", to=low)))
        history = json.loads(self.g.request(self.b))["public_actions"]
        self.assertEqual((history[-1]["move"], history[-1]["to"]), ("raise-to", low))

    def test_disconnected_seat_cannot_receive_gateway_view(self):
        self.t.disconnect(1, "bob", self.t.hand_id, "operator-offline")
        with self.assertRaises(GatewayError):
            self.g.view(self.b)
        self.assertEqual(json.loads(self.g.request(self.a))["public_actions"], [])
