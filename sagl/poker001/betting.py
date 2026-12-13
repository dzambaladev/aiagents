"""Pure Hold'em betting transitions. Engine state is trusted, not a player view."""

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Iterable

from .core import Card, evaluate, shuffled_deck, standard_deck


class Street(StrEnum):
    PREFLOP = "preflop"
    FLOP = "flop"
    TURN = "turn"
    RIVER = "river"
    SHOWDOWN = "showdown"
    FINISHED = "finished"  # hand ended without a showdown


_STREETS = (Street.PREFLOP, Street.FLOP, Street.TURN, Street.RIVER)


class Move(StrEnum):
    CHECK = "check"
    CALL = "call"
    FOLD = "fold"
    BET = "bet"
    RAISE_TO = "raise-to"
    ALL_IN = "all-in"


class IllegalAction(ValueError):
    """An invalid action leaves the original immutable hand unchanged."""


def _put(items, index, value):
    return items[:index] + (value,) + items[index + 1:]


def _clockwise(after: int, n: int) -> tuple[int, ...]:
    return tuple((after + step) % n for step in range(1, n + 1))


def _stacks(stacks: Iterable[int]) -> tuple[int, ...]:
    values = tuple(stacks)
    if not 2 <= len(values) <= 6 or any(type(x) is not int or x < 0 for x in values):
        raise ValueError("expected 2–6 seats with nonnegative integer stacks")
    return values


def rotate_button(button: int, stacks: Iterable[int]) -> int | None:
    """Next occupied seat clockwise, or None when the table cannot continue.

    Seat indices remain stable; a zero stack means an inactive seat at a new hand.
    This simulator uses a moving button, including transitions into heads-up.
    """
    values = _stacks(stacks)
    if type(button) is not int or not 0 <= button < len(values):
        raise ValueError("button must be a seat index")
    if sum(x > 0 for x in values) < 2:
        return None
    return next(i for i in _clockwise(button, len(values)) if values[i])


@dataclass(frozen=True, slots=True)
class LegalActions:
    moves: tuple[Move, ...]
    call_amount: int
    bet_bounds: tuple[int, int] | None = None
    raise_to_bounds: tuple[int, int] | None = None
    all_in_to: int | None = None


@dataclass(frozen=True, slots=True)
class Pot:
    amount: int
    eligible: tuple[int, ...]
    winners: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Settlement:
    contributions: tuple[int, ...]  # gross, prior to refunds
    refunds: tuple[int, ...]
    payouts: tuple[int, ...]
    pots: tuple[Pot, ...]


@dataclass(frozen=True, slots=True)
class Hand:
    button: int
    small_blind: int
    big_blind: int
    sb_seat: int
    bb_seat: int
    stacks: tuple[int, ...]
    seated: tuple[bool, ...]
    folded: tuple[bool, ...]
    contributions: tuple[int, ...]
    street_contributions: tuple[int, ...]
    street: Street
    board: tuple[Card, ...]
    actor: int | None
    current_bet: int
    last_full_raise: int
    acted_at: tuple[int | None, ...]  # price faced at each seat's last action
    initial_total: int
    _hole: tuple[tuple[Card, ...], ...]
    _deck: tuple[Card, ...]  # cards not yet dealt or burned
    _burns: tuple[Card, ...]
    settlement: Settlement | None = None

    @property
    def complete(self) -> bool:
        return self.settlement is not None

    def hole_cards(self, seat: int) -> tuple[Card, ...]:
        """Trusted engine accessor. Never serialize Hand for a player."""
        if type(seat) is not int or not 0 <= seat < len(self.stacks):
            raise ValueError("invalid seat")
        return self._hole[seat]

    def _live(self) -> tuple[int, ...]:
        return tuple(i for i, seated in enumerate(self.seated) if seated and not self.folded[i])

    def _funded(self) -> tuple[int, ...]:
        return tuple(i for i in self._live() if self.stacks[i])

    def _price(self, seat: int) -> int:
        if len(self._funded()) >= 2:
            return self.current_bet
        # When nobody can respond, short blinds/all-ins cannot oblige a
        # notional overcall. A lone player only owes actual live wagers.
        return max((self.street_contributions[i] for i in self._live() if i != seat), default=0)

    def legal_actions(self) -> LegalActions:
        """Only the actor's choices. Amount bounds are inclusive street totals.

        A no-limit wager below the minimum is represented by ALL_IN only.
        CALL can commit a short stack; ALL_IN then denotes the same chip effect.
        """
        if self.actor is None:
            return LegalActions((), 0)
        seat = self.actor
        before = self.street_contributions[seat]
        cap = before + self.stacks[seat]
        price = self._price(seat)
        owed = max(0, price - before)
        move = Move.CALL if owed else Move.CHECK
        options = [Move.FOLD, move]
        prev = self.acted_at[seat]
        reopen = prev is None or self.current_bet - prev >= self.last_full_raise
        can_increase = len(self._funded()) >= 2 and cap > price and reopen
        minimum = price + self.last_full_raise
        bet, raise_to = None, None
        if can_increase and cap >= minimum:
            if price == 0:
                options.append(Move.BET)
                bet = (minimum, cap)
            else:
                options.append(Move.RAISE_TO)
                raise_to = (minimum, cap)
        all_in = cap if (owed and cap <= price) or can_increase else None
        if all_in is not None:
            options.append(Move.ALL_IN)
        return LegalActions(tuple(options), min(owed, self.stacks[seat]), bet, raise_to, all_in)

    def act(self, seat: int, move: Move | str, to: int | None = None) -> "Hand":
        if self.actor is None or type(seat) is not int or seat != self.actor:
            raise IllegalAction("not this seat's turn")
        if not isinstance(move, str):
            raise IllegalAction("unknown action")
        try:
            kind = Move(move)
        except ValueError as e:
            raise IllegalAction("unknown action") from e
        actions = self.legal_actions()
        if kind not in actions.moves:
            raise IllegalAction("action not available")
        if kind in (Move.BET, Move.RAISE_TO):
            bounds = actions.bet_bounds if kind == Move.BET else actions.raise_to_bounds
            if bounds is None or type(to) is not int or not bounds[0] <= to <= bounds[1]:
                raise IllegalAction("street total outside legal bounds")
        elif to is not None:
            raise IllegalAction("this action takes no amount")

        previous = self.street_contributions[seat]
        if kind in (Move.BET, Move.RAISE_TO):
            pay = to - previous
        elif kind == Move.CALL:
            pay = actions.call_amount
        elif kind == Move.ALL_IN:
            pay = self.stacks[seat]
        else:
            pay = 0
        total = previous + pay
        price = self._price(seat)
        new_price = self.current_bet
        new_full_raise = self.last_full_raise
        if kind in (Move.BET, Move.RAISE_TO, Move.ALL_IN) and total > self.current_bet:
            new_price = total
            increment = total - self.current_bet
            if increment >= self.last_full_raise:
                new_full_raise = increment
        state = replace(
            self, actor=None, current_bet=new_price, last_full_raise=new_full_raise,
            stacks=_put(self.stacks, seat, self.stacks[seat] - pay),
            contributions=_put(self.contributions, seat, self.contributions[seat] + pay),
            street_contributions=_put(self.street_contributions, seat, total),
            acted_at=_put(self.acted_at, seat, max(price, total)),
            folded=_put(self.folded, seat, True) if kind == Move.FOLD else self.folded,
        )
        return _advance(state, seat)

    def assert_invariants(self) -> None:
        """Check card accounting, turn correctness and chip conservation."""
        if sum(self.stacks) + sum(self.contributions) != self.initial_total:
            raise AssertionError("chip total changed")
        if any(x < 0 for x in (*self.stacks, *self.contributions, *self.street_contributions)):
            raise AssertionError("negative chips")
        if any(street > total for street, total in zip(self.street_contributions, self.contributions)):
            raise AssertionError("street contribution exceeds hand contribution")
        all_cards = self.board + self._burns + self._deck + tuple(c for hand in self._hole for c in hand)
        if len(all_cards) != 52 or len(set(all_cards)) != 52:
            raise AssertionError("missing or duplicate card")
        if any(len(self._hole[i]) != (2 if yes else 0) for i, yes in enumerate(self.seated)):
            raise AssertionError("incorrect hole cards")
        size = {Street.PREFLOP: 0, Street.FLOP: 3, Street.TURN: 4, Street.RIVER: 5, Street.SHOWDOWN: 5}
        if (self.street in size and len(self.board) != size[self.street]
                or len(self._burns) != {0: 0, 3: 1, 4: 2, 5: 3}.get(len(self.board))):
            raise AssertionError("board or burn count")
        if self.settlement is None:
            if self.actor not in _pending(self):
                raise AssertionError("invalid turn")
        else:
            s = self.settlement
            if self.actor is not None or any(self.contributions):
                raise AssertionError("terminal hand not cleared")
            if sum(s.refunds) + sum(s.payouts) != sum(s.contributions):
                raise AssertionError("incorrect refunds/payouts")
            if sum(p.amount for p in s.pots) != sum(s.payouts):
                raise AssertionError("side pot accounting does not match payouts")


def start_hand(stacks: Iterable[int], *, button: int, small_blind: int, big_blind: int,
               seed: int = 0, deck: Iterable[Card] | None = None) -> Hand:
    """Deal one immutable hand. A custom full deck supports replay/test fixtures."""
    initial = _stacks(stacks)
    n = len(initial)
    seats = tuple(i for i in range(n) if initial[i])
    if len(seats) < 2 or type(button) is not int or button not in seats:
        raise ValueError("2–6 active seats and an active button are required")
    if type(small_blind) is not int or type(big_blind) is not int or not 0 < small_blind <= big_blind:
        raise ValueError("blinds must be positive integers, small <= big")
    cards = shuffled_deck(seed) if deck is None else tuple(deck)
    if len(cards) != 52 or any(not isinstance(card, Card) for card in cards) or set(cards) != set(standard_deck()):
        raise ValueError("deck must be a full permutation of 52 unique cards")
    order = tuple(i for i in _clockwise(button, n) if initial[i])
    if len(seats) == 2:
        sb, bb = button, order[0]
    else:
        sb, bb = order[:2]
    hole = [() for _ in initial]
    # Deal clockwise left of the button; heads-up that starts at the BB.
    deal_order = order
    pos = 0
    for _ in range(2):
        for i in deal_order:
            hole[i] += (cards[pos],)
            pos += 1
    wagers = [0] * n
    wagers[sb] = min(initial[sb], small_blind)
    wagers[bb] = min(initial[bb], big_blind)
    state = Hand(
        button=button, small_blind=small_blind, big_blind=big_blind,
        sb_seat=sb, bb_seat=bb, stacks=tuple(a-b for a,b in zip(initial, wagers)),
        seated=tuple(bool(x) for x in initial), folded=(False,)*n,
        contributions=tuple(wagers), street_contributions=tuple(wagers),
        street=Street.PREFLOP, board=(), actor=None, current_bet=big_blind,
        last_full_raise=big_blind, acted_at=(None,)*n, initial_total=sum(initial),
        _hole=tuple(hole), _deck=cards[pos:], _burns=(),
    )
    return _advance(state, bb)


def _pending(state: Hand) -> tuple[int, ...]:
    funded = state._funded()
    if len(funded) == 1:
        sole = funded[0]
        return funded if state.street_contributions[sole] < state._price(sole) else ()
    return tuple(i for i in funded if state.acted_at[i] is None
                 or state.street_contributions[i] < state.current_bet)


def _advance(state: Hand, after: int) -> Hand:
    while True:
        if len(state._live()) == 1:
            return _settle(state, Street.FINISHED)
        pending = _pending(state)
        if pending:
            actor = next(i for i in _clockwise(after, len(state.stacks)) if i in pending)
            return replace(state, actor=actor)
        if state.street == Street.RIVER:
            return _settle(state, Street.SHOWDOWN)
        step = _STREETS.index(state.street) + 1
        deal = 3 if step == 1 else 1
        state = replace(
            state, street=_STREETS[step],
            board=state.board + state._deck[1:1+deal],
            _burns=state._burns + state._deck[:1], _deck=state._deck[1+deal:],
            street_contributions=(0,)*len(state.stacks), acted_at=(None,)*len(state.stacks),
            current_bet=0, last_full_raise=state.big_blind,
        )
        after = state.button


def _settle(state: Hand, street: Street) -> Hand:
    gross = state.contributions
    n = len(gross)
    net = list(gross)
    refunds = [0]*n
    payouts = [0]*n
    largest = max(net)
    if largest > 0 and net.count(largest) == 1:
        high = net.index(largest)
        second = max(x for i, x in enumerate(net) if i != high)
        refunds[high] = largest - second
        net[high] = second
    live = state._live()
    order = _clockwise(state.button, n)  # first winner left of button gets first odd chip
    ranks = ({i: evaluate(state._hole[i] + state.board) for i in live}
             if street == Street.SHOWDOWN else {})
    layers = []
    previous = 0
    for level in sorted(set(net) - {0}):
        contributors = tuple(i for i, value in enumerate(net) if value >= level)
        amount = (level - previous) * len(contributors)
        eligible = tuple(i for i in order if i in live and i in contributors)
        if not eligible:
            raise AssertionError("pot with no eligible seat")
        # Folded contributors can create bookkeeping levels, not separate
        # award pots. Merge adjacent layers with identical eligible players
        # before calculating odd chips.
        if layers and layers[-1][1] == eligible:
            layers[-1] = (layers[-1][0] + amount, eligible)
        else:
            layers.append((amount, eligible))
        previous = level
    pots = []
    for amount, eligible in layers:
        if ranks:
            best = max(ranks[i] for i in eligible)
            winners = tuple(i for i in eligible if ranks[i] == best)
        else:
            winners = eligible
        share, odd = divmod(amount, len(winners))
        for j, i in enumerate(winners):
            payouts[i] += share + (j < odd)
        pots.append(Pot(amount, eligible, winners))
    return replace(
        state, street=street, actor=None, current_bet=0,
        stacks=tuple(a+b+c for a,b,c in zip(state.stacks, refunds, payouts)),
        contributions=(0,)*n, street_contributions=(0,)*n,
        settlement=Settlement(gross, tuple(refunds), tuple(payouts), tuple(pots)),
    )
