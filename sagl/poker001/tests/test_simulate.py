import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from random import Random
import unittest

from poker001.protocol import HandProtocol, ProtocolError
from poker001.simulate import RandomBot, ScriptedBot, main, run_hand, simulate


class IntegrationTests(unittest.TestCase):
    def test_seeded_mixed_batch_covers_all_seat_counts_and_replays(self):
        result = simulate(25, 20261213)
        self.assertEqual(result, simulate(25, 20261213))
        self.assertEqual(result["by_seats"], {str(n): 5 for n in range(2, 7)})
        self.assertEqual(result["verified_replays"], 25)
        self.assertEqual(result["showdowns"] + result["fold_finishes"], 25)
        self.assertEqual(sum(result["action_counts"].values()), result["actions"])
        self.assertEqual(result["errors"], 0)
        self.assertNotEqual(result["fingerprint_sha256"], simulate(25, 27)["fingerprint_sha256"])

    def test_scripted_and_random_legal_actions(self):
        scripted = simulate(10, 17, "scripted")
        random = simulate(10, 17, "random")
        self.assertTrue(set(scripted["action_counts"]) <= {"call", "check", "fold"})
        self.assertEqual(scripted["verified_replays"], 10)
        self.assertEqual(random["verified_replays"], 10)
        self.assertNotEqual(scripted["fingerprint_sha256"], random["fingerprint_sha256"])
        bot = RandomBot(Random(17))
        for key, move in (("bet_bounds", "bet"), ("raise_to_bounds", "raise-to")):
            action, amount = bot.choose({"legal_actions": {"moves": [move], key: [23, 24]}})
            self.assertEqual(action, move)
            self.assertTrue(23 <= amount <= 24)

    def test_actor_projection_only_and_auto_runout_from_posted_blinds(self):
        a, cap = HandProtocol.start((3, 7), hand_id="short", button=0, small_blind=5,
                                    big_blind=10, seed=2, salt=b"t"*32)
        out = run_hand(a, cap, (ScriptedBot(), ScriptedBot()))
        self.assertTrue(out.showdown)
        self.assertEqual(out.actions, ())
        self.assertEqual(out.events, 1)
        self.assertTrue(out.refunded)

        class ViewOnly:
            def choose(self, view):
                assert view["actor"] == view["seat"]
                assert not ({"deck", "seed", "salt", "opponents", "journal"} & view.keys())
                assert len(view["own_cards"]) == 2
                return ScriptedBot().choose(view)

        b, cap = HandProtocol.start((100, 100, 100), hand_id="projection", button=0,
                                    small_blind=5, big_blind=10, seed=2, salt=b"t"*32)
        out = run_hand(b, cap, (ViewOnly(), ViewOnly(), ViewOnly()))
        self.assertTrue(out.showdown)
        self.assertGreater(out.events, 1)

    def test_disconnected_three_to_two_carries_stack_and_button(self):
        session, cap = HandProtocol.start((100, 100, 100), hand_id="depart", button=0,
                                          small_blind=5, big_blind=10, seed=12, salt=b"t"*32)
        session.disconnect(1, "provider-departed")
        bot = ScriptedBot()
        out = run_hand(session, cap, (bot, bot, bot))
        self.assertTrue(out.showdown)
        follow = session.continuation()
        self.assertEqual(follow.button, 2)
        self.assertEqual(follow.cash_outs, (0, 95, 0))
        self.assertEqual(sum(follow.stacks) + sum(follow.cash_outs), 300)
        self.assertEqual(follow.stacks[1], 0)
        nxt, cap = HandProtocol.start(follow.stacks, hand_id="after-depart", button=follow.button,
                                      small_blind=5, big_blind=10, seed=13, salt=b"u"*32)
        result = run_hand(nxt, cap, (bot, bot, bot))
        self.assertTrue(result.showdown)
        self.assertEqual(nxt.trusted_hand.seated, (True, False, True))

    def test_illegal_bot_move_is_not_silently_replaced(self):
        class InvalidBot:
            def choose(self, view):
                return "check", None

        session, cap = HandProtocol.start((100, 100), hand_id="illegal", button=0,
                                          small_blind=5, big_blind=10, seed=12, salt=b"t"*32)
        with self.assertRaises(ProtocolError):
            run_hand(session, cap, (InvalidBot(), ScriptedBot()))
        self.assertEqual(len(session.trusted_events), 1)
        self.assertEqual(session.turn_id, "illegal:0")

    def test_cli_json_and_argument_failure(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--hands", "5", "--seed", "1", "--mode", "mixed"]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["hands"], 5)
        self.assertEqual(result["verified_replays"], 5)
        self.assertEqual(len(result["fingerprint_sha256"]), 64)
        self.assertTrue({"deck", "salt", "board", "journal"}.isdisjoint(result))
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
            main(["--hands", "0"])
        self.assertEqual(exc.exception.code, 2)
