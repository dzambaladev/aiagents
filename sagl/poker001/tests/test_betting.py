import unittest

from poker001.betting import IllegalAction, Move, Street, rotate_button, start_hand
from poker001.core import Card, standard_deck


def rigged(prefix):
    known = tuple(Card.parse(x) for x in prefix.split())
    assert len(known) == len(set(known))
    return known + tuple(x for x in standard_deck() if x not in known)


def new(stacks, *, button=0, small=5, big=10, deck=None):
    state = start_hand(stacks, button=button, small_blind=small, big_blind=big, seed=43, deck=deck)
    state.assert_invariants()
    return state


def play(state, *choices):
    for seat, *action in choices:
        state = state.act(seat, *action)
        state.assert_invariants()
    return state


def passive(state):
    steps = 0
    while not state.complete:
        kind = Move.CHECK if Move.CHECK in state.legal_actions().moves else Move.CALL
        state = play(state, (state.actor, kind))
        steps += 1
        assert steps <= 24
    return state


class OrderTests(unittest.TestCase):
    def test_heads_up_button_and_postflop_order(self):
        state = new((100, 120), deck=standard_deck())
        self.assertEqual((state.button, state.sb_seat, state.bb_seat, state.actor), (0, 0, 1, 0))
        self.assertEqual(tuple(map(str, state.hole_cards(1))), ("2c", "4c"))
        self.assertEqual(tuple(map(str, state.hole_cards(0))), ("3c", "5c"))
        state = play(state, (0, "call"), (1, "check"))
        self.assertEqual((state.street, state.actor), (Street.FLOP, 1))
        self.assertEqual(tuple(map(str, state.board)), ("7c", "8c", "9c"))
        state = play(state, (1, "check"), (0, "check"))
        self.assertEqual((state.street, state.actor, str(state.board[-1])), (Street.TURN, 1, "Jc"))
        state = play(state, (1, "check"), (0, "check"))
        self.assertEqual((state.street, state.actor, str(state.board[-1])), (Street.RIVER, 1, "Kc"))
        state = play(state, (1, "check"), (0, "check"))
        self.assertEqual((state.street, state.actor), (Street.SHOWDOWN, None))

    def test_multiway_positions_and_rotation(self):
        for n in range(3, 7):
            with self.subTest(n=n):
                state = new((100,) * n)
                self.assertEqual((state.sb_seat, state.bb_seat, state.actor), (1, 2, 3 % n))
                for _ in range(n):
                    choice = "check" if state.actor == 2 else "call"
                    state = play(state, (state.actor, choice))
                self.assertEqual((state.street, state.actor), (Street.FLOP, 1))
                self.assertEqual(rotate_button(0, (100,) * n), 1)
        self.assertEqual(rotate_button(0, (10, 0, 0, 10)), 3)
        self.assertEqual(rotate_button(3, (10, 0, 0, 10)), 0)
        self.assertIsNone(rotate_button(1, (10, 0, 0, 0)))
        state = new((100, 0, 70, 0), button=2)
        self.assertEqual((state.sb_seat, state.bb_seat, state.actor), (2, 0, 2))
        self.assertEqual(state.hole_cards(1), ())

    def test_cfg_integer_chips_and_full_unique_deck_required(self):
        for stacks in [(10,), (1,) * 7, (10, -1), (10, False), (10, 1.5), (10, 0)]:
            with self.subTest(stacks=stacks), self.assertRaises(ValueError):
                new(stacks)
        for small, big in [(0, 1), (2, 1), (True, 2), (1, 2.5)]:
            with self.subTest(small=small, big=big), self.assertRaises(ValueError):
                new((10, 10), small=small, big=big)
        with self.assertRaises(ValueError):
            new((10, 10), button=2)
        with self.assertRaises(ValueError):
            new((10, 10), deck=(standard_deck()[0],) * 52)


class BettingTests(unittest.TestCase):
    def test_bounds_check_call_bet_raise_and_allin(self):
        state = new((100, 100))
        self.assertEqual(state.legal_actions().raise_to_bounds, (20, 100))
        self.assertEqual(state.legal_actions().call_amount, 5)
        self.assertEqual(state.legal_actions().all_in_to, 100)
        state = play(state, (0, "raise-to", 30))
        self.assertEqual(state.last_full_raise, 20)
        self.assertEqual(state.legal_actions().raise_to_bounds, (50, 100))
        state = play(state, (1, "call"))
        self.assertEqual(state.legal_actions().bet_bounds, (10, 70))
        state = play(state, (1, "bet", 11))
        self.assertEqual(state.legal_actions().raise_to_bounds, (22, 70))
        state = play(state, (0, "all-in"), (1, "all-in"))
        self.assertEqual(state.street, Street.SHOWDOWN)

    def test_invalid_calls_do_not_change_state(self):
        state = new((100, 100))
        initial = new((100, 100))
        cases = [(1, "call"), (False, "call"), (0, "check"), (0, "bet", 20),
                 (0, "raise-to", 19), (0, "raise-to", 101), (0, "raise-to", True),
                 (0, "raise-to", 20.0), (0, "call", 5), (0, "all-in", 100),
                 (0, "nonsense"), (0, {"move": "call"})]
        for args in cases:
            with self.subTest(args=args), self.assertRaises(IllegalAction):
                state.act(*args)
            self.assertEqual(state, initial)
        done = passive(state)
        with self.assertRaises(IllegalAction):
            done.act(0, "check")

    def test_short_allin_does_not_reopen_alone(self):
        state = new((500, 500, 150), small=1, big=2)
        state = play(state, (0, "raise-to", 100), (1, "call"), (2, "all-in"))
        self.assertEqual((state.actor, state.current_bet, state.last_full_raise), (0, 150, 98))
        self.assertEqual(state.legal_actions().moves, (Move.FOLD, Move.CALL))
        with self.assertRaises(IllegalAction):
            state.act(0, "all-in")
        state = play(state, (0, "call"), (1, "call"))
        self.assertEqual(state.street, Street.FLOP)

    def test_cumulative_short_allins_reopen_only_for_earlier_actor(self):
        # Flop: A (seat 1) bets 100, B all-in 150, C calls, D all-in 200.
        state = new((210, 500, 160, 500))
        state = play(state, (3, "call"), (0, "call"), (1, "call"), (2, "check"))
        state = play(state, (1, "bet", 100), (2, "all-in"), (3, "call"), (0, "all-in"))
        self.assertEqual((state.actor, state.current_bet, state.last_full_raise), (1, 200, 100))
        self.assertEqual(state.legal_actions().raise_to_bounds, (300, 490))
        state = play(state, (1, "call"))
        self.assertEqual(state.actor, 3)
        self.assertEqual(state.legal_actions().moves, (Move.FOLD, Move.CALL))
        state = play(state, (3, "call"))
        self.assertEqual(state.street, Street.TURN)

    def test_short_open_allin_and_full_raise_by_unacted_player(self):
        state = new((100, 14, 100))
        state = play(state, (0, "call"), (1, "call"), (2, "check"))
        self.assertEqual(state.legal_actions().bet_bounds, None)
        self.assertEqual(state.legal_actions().all_in_to, 4)
        state = play(state, (1, "all-in"))
        self.assertEqual(state.legal_actions().raise_to_bounds, (14, 90))
        state = play(state, (2, "raise-to", 14), (0, "call"))
        self.assertEqual(state.street, Street.TURN)

    def test_one_funded_player_owes_only_live_actual_price(self):
        state = new((100, 3))
        self.assertTrue(state.complete)  # SB already posted five, BB posted three
        self.assertEqual(state.settlement.refunds, (2, 0))
        state = new((100, 7))
        self.assertEqual(state.legal_actions().call_amount, 2)
        self.assertEqual(state.legal_actions().moves, (Move.FOLD, Move.CALL))
        state = play(state, (0, "call"))
        self.assertEqual(state.settlement.contributions, (7, 7))

    def test_short_big_blind_does_not_remove_full_bring_in_multiway(self):
        state = new((100, 100, 7))
        self.assertEqual(state.legal_actions().call_amount, 10)
        self.assertEqual(state.legal_actions().raise_to_bounds, (20, 100))
        state = play(state, (0, "call"), (1, "call"))
        self.assertEqual((state.street, state.actor), (Street.FLOP, 1))

    def test_short_call_allin_runs_board(self):
        state = new((7, 100))
        self.assertEqual(state.legal_actions().call_amount, 2)
        self.assertEqual(state.legal_actions().all_in_to, 7)
        by_call = play(state, (0, "call"))
        by_allin = play(state, (0, "all-in"))
        self.assertEqual(by_call, by_allin)
        self.assertEqual(by_call.settlement.refunds, (0, 3))
        self.assertEqual(len(by_call.board), 5)


class SettlementTests(unittest.TestCase):
    def test_uncalled_raise_refunded_on_fold(self):
        state = play(new((100, 100)), (0, "raise-to", 70), (1, "fold"))
        self.assertEqual(state.street, Street.FINISHED)
        self.assertEqual(state.board, ())
        self.assertEqual(state.settlement.refunds, (60, 0))
        self.assertEqual(state.settlement.payouts, (20, 0))
        self.assertEqual(state.stacks, (110, 90))

    def test_short_winner_cannot_take_sidepot(self):
        # Deal to seats 1, 2, 0: KK, QQ, AA respectively.
        deck = rigged("Ks Qd Ad Kd Qs As Tc 2c 3d 5h Jc 8s 4c 9c")
        state = play(new((40, 100, 200), deck=deck),
                     (0, "all-in"), (1, "all-in"), (2, "call"))
        self.assertEqual(state.street, Street.SHOWDOWN)
        self.assertEqual([p.amount for p in state.settlement.pots], [120, 120])
        self.assertEqual([p.winners for p in state.settlement.pots], [(0,), (1,)])
        self.assertEqual(state.stacks, (120, 120, 100))

    def test_split_with_folded_money_and_odd_chip_left_of_button(self):
        deck = rigged("2c 3c 4c 2d 3d 4d 5c Ts Js Qs 6c Ks 7c As")
        state = play(new((100, 100, 100), deck=deck), (0, "call"), (1, "fold"), (2, "check"))
        state = passive(state)
        self.assertEqual(state.settlement.payouts, (12, 0, 13))
        self.assertEqual(state.stacks, (102, 95, 103))
        self.assertNotIn(1, tuple(i for pot in state.settlement.pots for i in pot.eligible))

    def test_multiple_sidepots_and_uncalled_excess(self):
        deck = rigged("Qd Kd Ad Jd Qh Kh Ah Jh 2d 2c 3c 5h 5c 8s 4c 9c")
        state = play(new((220, 30, 60, 100), deck=deck),
                     (3, "all-in"), (0, "all-in"), (1, "call"), (2, "call"))
        self.assertEqual(state.settlement.contributions, (220, 30, 60, 100))
        self.assertEqual(state.settlement.refunds, (120, 0, 0, 0))
        self.assertEqual([pot.amount for pot in state.settlement.pots], [120, 90, 80])
        self.assertEqual([pot.winners for pot in state.settlement.pots], [(3,), (3,), (3,)])
        self.assertEqual(state.stacks, (120, 0, 0, 290))

    def test_folded_contribution_levels_do_not_create_extra_odd_chips(self):
        deck = rigged("2c 3c 4c 5c 6c 2d 3d 4d 5d 6d 7c Ts Js Qs 8c Ks 9c As")
        state = new((100,) * 5, small=1, big=2, deck=deck)
        state = play(state, (3, "raise-to", 5), (4, "call"), (0, "call"),
                     (1, "fold"), (2, "fold"))
        state = play(state, (3, "check"), (4, "bet", 7), (0, "call"), (3, "fold"))
        state = passive(state)
        self.assertEqual(state.settlement.contributions, (12, 1, 2, 5, 12))
        self.assertEqual([p.amount for p in state.settlement.pots], [32])
        self.assertEqual(state.settlement.payouts, (16, 0, 0, 0, 16))
