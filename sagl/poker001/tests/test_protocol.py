import json
import unittest
from dataclasses import FrozenInstanceError, replace

from poker001.betting import Move
from poker001.protocol import AuditPermit, HandProtocol, ProtocolError, ReplayError, replay


def new(stacks=(100, 100), *, hand_id="hand-1", seed=17, salt=bytes(range(32))):
    return HandProtocol.start(stacks, hand_id=hand_id, button=0, small_blind=5,
                              big_blind=10, seed=seed, salt=salt)


def message(session, rid, move, **extras):
    return json.dumps({"version": 1, "turn_id": session.turn_id,
                       "request_id": rid, "move": move, **extras})


def submit(session, move, rid, **extras):
    return session.submit(session.trusted_hand.actor, message(session, rid, move, **extras))


def finish(session):
    step = 0
    while not session.trusted_hand.complete:
        legal = session.trusted_hand.legal_actions().moves
        submit(session, "check" if Move.CHECK in legal else "call", f"auto-{step}")
        step += 1
        assert step < 30
    return session


class ProjectionTests(unittest.TestCase):
    def test_view_has_explicit_allowlist_and_only_own_private_cards(self):
        session, _ = new((100, 100, 100))
        sets = []
        expected = {"version", "hand_id", "commitment", "seat", "own_cards", "board", "stacks",
                    "contributions", "street_contributions", "street", "button", "actor", "turn_id",
                    "folded", "active_seats", "legal_actions", "complete", "settlement"}
        for seat in range(3):
            view = json.loads(session.player_view(seat))
            self.assertEqual(set(view), expected)
            self.assertEqual(view["own_cards"], list(map(str, session.trusted_hand.hole_cards(seat))))
            self.assertEqual(view["version"], 1)
            self.assertEqual(view["turn_id"], session.turn_id)
            self.assertEqual(view["commitment"], session.commitment)
            self.assertEqual(view["legal_actions"] is not None, seat == session.trusted_hand.actor)
            sets.append(set(view["own_cards"]))
        self.assertEqual(len(set.union(*sets)), 6)
        finish(session)
        for seat in range(3):
            view = json.loads(session.player_view(seat))
            self.assertEqual(set(view), expected)
            private = set(view["own_cards"])
            for other in range(3):
                if other != seat:
                    self.assertTrue(private.isdisjoint(sets[other]))
            self.assertNotIn("deck", view)
            self.assertEqual(set(view["settlement"]), {"payouts", "refunds"})
            self.assertEqual(len(view["board"]), 5)
            self.assertIsNone(view["legal_actions"])

    def test_invalid_seat_coordinate_is_rejected(self):
        session, _ = new((100, 0, 100))
        for seat in (1, -1, 99, False, "0"):
            with self.subTest(seat=seat), self.assertRaises(ProtocolError):
                session.player_view(seat)

    def test_hand_ids_scope_turns_and_commits(self):
        a, _ = new(hand_id="one")
        b, _ = new(hand_id="two")
        self.assertNotEqual(a.turn_id, b.turn_id)
        self.assertNotEqual(a.commitment, b.commitment)
        with self.assertRaises(ProtocolError):
            b.submit(0, message(a, "id-1", "call"))


class RequestTests(unittest.TestCase):
    def test_duplicate_same_request_returns_original_result_even_after_new_turn(self):
        session, _ = new()
        first = message(session, "id-1", "call")
        result = session.submit(0, first)
        # Same JSON fields with different key order/spacing is an identical request.
        same = json.dumps(json.loads(first), sort_keys=True, separators=(",", ":"))
        self.assertEqual(session.submit(0, same), result)
        submit(session, "check", "id-2")
        snapshot = session.trusted_events
        self.assertEqual(session.submit(0, first), result)
        self.assertEqual(session.trusted_events, snapshot)
        self.assertEqual(result.first_event, 1)
        self.assertEqual(result.last_event, 1)

    def test_conflict_wrong_seat_and_stale_turn_leave_everything_unchanged(self):
        session, _ = new()
        initial_turn = session.turn_id
        first = message(session, "id-1", "call")
        with self.assertRaises(ProtocolError):
            session.submit(1, first)
        session.submit(0, first)
        old = session.trusted_hand, session.trusted_events
        bad = json.loads(first)
        bad["move"] = "fold"
        with self.assertRaises(ProtocolError):
            session.submit(0, json.dumps(bad))
        with self.assertRaises(ProtocolError):
            session.timeout(0, initial_turn, "id-1")
        bad["request_id"] = "id-2"
        with self.assertRaises(ProtocolError):
            session.submit(1, json.dumps(bad))
        self.assertEqual(old, (session.trusted_hand, session.trusted_events))

    def test_strict_json_json_type_move_amount_and_duplicate_keys(self):
        session, _ = new()
        valid = message(session, "request", "raise-to", to=20)
        rejected = [
            valid.replace('"to": 20', '"to": true'), valid.replace('"to": 20', '"to": 20.0'),
            valid.replace('"to": 20', '"to": 19'), valid.replace('"to": 20', '"to": NaN'),
            valid.replace('"version": 1', '"version": true'),
            valid.replace('"version": 1', '"version": 1, "version": 1'),
            valid.replace('"version": 1', '"version": 2'),
            valid.replace('"raise-to"', '"call"'),
            valid.replace('"to": 20', '"unknown": 20'), valid.replace(', "to": 20', ''),
            valid.replace('"raise-to"', '"push"'), "[]", "{", "x"*2050, None,
        ]
        old = session.trusted_hand, session.trusted_events
        for body in rejected:
            with self.subTest(body=str(body)[:70]), self.assertRaises(ProtocolError):
                session.submit(0, body)
            self.assertEqual((session.trusted_hand, session.trusted_events), old)
        session.submit(0, valid)
        self.assertEqual(session.trusted_hand.current_bet, 20)


class JournalTests(unittest.TestCase):
    def test_start_precedes_commands_and_events_are_immutable(self):
        session, permit = new()
        first = session.trusted_events
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].kind, "start")
        d = json.loads(first[0].details_json)
        self.assertEqual(d["commitment"], session.commitment)
        self.assertNotIn("salt", d)
        self.assertNotIn("deck", d)
        with self.assertRaises(FrozenInstanceError):
            first[0].kind = "anything"
        with self.assertRaises(PermissionError):
            session.audit_reveal(permit)
        finish(session)
        self.assertEqual(len(first), 1)
        seqs = [x.seq for x in session.trusted_events]
        self.assertEqual(seqs, list(range(len(seqs))))

    def test_auditor_permit_is_hand_specific_and_reveal_is_posthand(self):
        a, permit_a = new()
        b, permit_b = new(hand_id="other")
        with self.assertRaises(PermissionError):
            a.audit_reveal(permit_a)
        finish(a)
        for p in (None, AuditPermit(), permit_b):
            with self.subTest(p=p), self.assertRaises(PermissionError):
                a.audit_reveal(p)
        bundle = a.audit_reveal(permit_a)
        self.assertEqual((len(bundle.deck), len(set(bundle.deck))), (52, 52))
        self.assertEqual(bundle, a.audit_reveal(permit_a))
        self.assertFalse(b.trusted_hand.complete)

    def test_seeded_replay_reconstructs_every_event_and_state(self):
        a, permit = new((99, 100, 101))
        submit(a, "call", "move-1")
        a.disconnect(2, "depart")
        a.timeout(1, a.turn_id, "outage")
        finish(a)
        clean = replay(a.audit_reveal(permit), expected_commitment=a.commitment)
        self.assertEqual(clean.trusted_hand, a.trusted_hand)
        self.assertEqual(clean.trusted_events, a.trusted_events)
        self.assertEqual(clean.continuation(), a.continuation())

    def test_deck_nonce_pinned_commitment_and_event_tampering_detected(self):
        session, permit = new()
        first_commit = session.commitment
        finish(session)
        bundle = session.audit_reveal(permit)
        reordered = (bundle.deck[1], bundle.deck[0]) + bundle.deck[2:]
        altered = replace(bundle.events[1], state_sha256="0" * 64)
        for bad in (
            replace(bundle, deck=reordered), replace(bundle, salt_hex="99"*32),
            replace(bundle, events=(bundle.events[0], altered, *bundle.events[2:])),
            replace(bundle, events=bundle.events[:-1]),
            replace(bundle, events=(bundle.events[0], bundle.events[1], *bundle.events[1:])),
        ):
            with self.subTest(case=bad.events[1].kind), self.assertRaises(ReplayError):
                replay(bad, expected_commitment=first_commit)
        with self.assertRaises(ReplayError):
            replay(bundle, expected_commitment="0"*64)

    def test_distinct_salts_change_commitment_without_changing_deal(self):
        a, _ = new(salt=b"a"*32)
        b, _ = new(salt=b"b"*32)
        self.assertNotEqual(a.commitment, b.commitment)
        self.assertEqual(a.trusted_hand, b.trusted_hand)
        with self.assertRaises(ProtocolError):
            new(salt=b"insufficient")


class FallbackTests(unittest.TestCase):
    def test_same_check_effect_different_cause(self):
        voluntary, _ = new()
        automated, permit = new()
        for session in (voluntary, automated):
            submit(session, "call", "call-first")
        submit(voluntary, "check", "check-turn")
        automated.timeout(1, automated.turn_id, "timeout-turn")
        self.assertEqual(voluntary.trusted_hand, automated.trusted_hand)
        self.assertEqual(voluntary.player_view(0), automated.player_view(0))
        self.assertEqual(voluntary.trusted_events[-1].kind, "action")
        self.assertEqual(automated.trusted_events[-1].kind, "timeout")
        self.assertEqual(json.loads(automated.trusted_events[-1].details_json)["move"], "check")
        finish(automated)
        self.assertEqual(replay(automated.audit_reveal(permit), expected_commitment=automated.commitment)
                         .trusted_events, automated.trusted_events)

    def test_same_fold_effect_different_cause(self):
        manual, _ = new()
        automatic, permit = new()
        before = automatic.turn_id
        submit(manual, "fold", "fold-first")
        receipt = automatic.timeout(0, before, "timeout-first")
        self.assertEqual(automatic.timeout(0, before, "timeout-first"), receipt)
        self.assertEqual(manual.trusted_hand, automatic.trusted_hand)
        self.assertEqual(manual.player_view(1), automatic.player_view(1))
        self.assertEqual(manual.trusted_events[-1].kind, "action")
        self.assertEqual(automatic.trusted_events[-1].kind, "timeout")
        self.assertEqual(json.loads(automatic.trusted_events[-1].details_json)["move"], "fold")
        self.assertEqual(replay(automatic.audit_reveal(permit), expected_commitment=automatic.commitment)
                         .trusted_hand, automatic.trusted_hand)

    def test_disconnect_offturn_keeps_seat_until_hand_ends_then_three_to_two(self):
        a, permit = new((100, 100, 100))
        first_receipt = a.disconnect(1, "offturn")
        self.assertEqual(a.disconnect(1, "offturn"), first_receipt)
        self.assertEqual(a.trusted_hand.actor, 0)
        self.assertTrue(a.trusted_hand.seated[1])
        with self.assertRaises(ProtocolError):
            a.continuation()
        submit(a, "call", "turn-0")
        self.assertTrue(a.trusted_hand.folded[1])
        self.assertTrue(a.trusted_hand.seated[1])
        self.assertEqual([e.kind for e in a.trusted_events], ["start", "disconnect", "action", "disconnect_fallback"])
        finish(a)
        next_lineup = a.continuation()
        self.assertTrue(next_lineup.can_continue)
        self.assertEqual(next_lineup.cash_outs, (0, 95, 0))
        self.assertEqual(next_lineup.stacks[1], 0)
        self.assertEqual(sum(next_lineup.stacks) + sum(next_lineup.cash_outs), 300)
        self.assertEqual(replay(a.audit_reveal(permit), expected_commitment=a.commitment).continuation(), next_lineup)
        nxt, _ = HandProtocol.start(next_lineup.stacks, hand_id="next", button=next_lineup.button,
                                    small_blind=5, big_blind=10, seed=18)
        self.assertEqual(nxt.trusted_hand.seated, (True, False, True))
        self.assertEqual(nxt.trusted_hand.sb_seat, next_lineup.button)

    def test_disconnect_onturn_then_two_to_one_stops(self):
        a, permit = new()
        a.disconnect(0, "depart")
        self.assertEqual(a.trusted_hand.seated, (True, True))
        self.assertTrue(a.trusted_hand.complete)
        self.assertEqual([e.kind for e in a.trusted_events], ["start", "disconnect", "disconnect_fallback"])
        result = a.continuation()
        self.assertFalse(result.can_continue)
        self.assertEqual(result.stacks, (0, 105))
        self.assertEqual(result.cash_outs, (95, 0))
        self.assertEqual(replay(a.audit_reveal(permit), expected_commitment=a.commitment).continuation(), result)

    def test_disconnected_seat_can_fallback_check_if_it_owes_nothing(self):
        a, _ = new()
        submit(a, "call", "call-first")
        a.disconnect(1, "depart")
        self.assertEqual(a.trusted_events[-1].kind, "disconnect_fallback")
        self.assertEqual(json.loads(a.trusted_events[-1].details_json)["move"], "check")
        self.assertFalse(a.trusted_hand.folded[1])
        self.assertEqual(a.trusted_hand.street.value, "flop")
        # A separate fallback check is logged on the flop; no invented action
        # from the disconnected provider, and the live seat can still act.
        self.assertEqual(a.trusted_events[-2].kind, "disconnect_fallback")
        self.assertEqual(a.trusted_hand.actor, 0)
