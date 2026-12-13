"""Trusted in-process table over the unmodified POKER-001 hand protocol."""

from dataclasses import dataclass, replace
import re

from poker001.betting import rotate_button
from poker001.protocol import HandProtocol


class TableError(ValueError):
    """Rejected table transition."""


_ID = re.compile(r"[A-Za-z0-9_-]{1,40}", re.ASCII)


def identifier(value):
    if type(value) is not str or _ID.fullmatch(value) is None:
        raise TableError("invalid identifier")
    return value


def positive(value):
    if type(value) is not int or value <= 0:
        raise TableError("expected a positive integer chip amount")
    return value


@dataclass(frozen=True)
class Seat:
    participant: str
    stack: int
    connected: bool = True


@dataclass(frozen=True)
class LedgerEntry:
    kind: str
    seat: int
    participant: str
    chips: int                 # positive enters the table; negative leaves


class Table:
    """Seat IDs are fixed slot numbers. Participant IDs survive loss of funding.

    The button starts from the configured first slot (or next funded slot).
    Subsequently it moves clockwise from the previous hand's button, even
    into heads-up, retaining the accepted POKER-001 convention.
    """

    def __init__(self, session_id, players, *, small_blind=1, big_blind=2, first_button=0):
        self.session_id = identifier(session_id)
        self.small_blind, self.big_blind = positive(small_blind), positive(big_blind)
        if small_blind > big_blind:
            raise TableError("small blind exceeds big blind")
        seats = []
        ledger = []
        ids = set()
        for i, player in enumerate(players):
            if player is None:
                seats.append(None)
                continue
            participant, chips = player
            identifier(participant)
            positive(chips)
            if participant in ids:
                raise TableError("participant already seated")
            ids.add(participant)
            seats.append(Seat(participant, chips))
            ledger.append(LedgerEntry("buy_in", i, participant, chips))
        if not 2 <= len(seats) <= 6:
            raise TableError("table requires 2–6 slots")
        if type(first_button) is not int or not 0 <= first_button < len(seats):
            raise TableError("invalid first button")
        self._seats = seats
        self._ledger = ledger
        self._first_button = first_button
        self._previous_button = None
        self._number = 0
        self._protocol = None
        self._permit = None
        self.assert_invariants()

    @property
    def seats(self):
        return tuple(self._seats)

    @property
    def ledger(self):
        return tuple(self._ledger)

    @property
    def hand_id(self):
        return None if self._protocol is None else f"{self.session_id}-{self._number}"

    @property
    def hand(self):
        return None if self._protocol is None else self._protocol.trusted_hand

    @property
    def can_start(self):
        return self._protocol is None and sum(bool(s and s.connected and s.stack) for s in self._seats) >= 2

    def _active(self):
        if self._protocol is None:
            raise TableError("no active hand")
        return self._protocol

    def start(self, *, seed=None, deck=None, salt=None):
        if not self.can_start:
            raise TableError("active hand or fewer than two funded seats")
        stacks = tuple(s.stack if s and s.connected else 0 for s in self._seats)
        button = (self._first_button if stacks[self._first_button] else
                  rotate_button(self._first_button, stacks)) if self._previous_button is None else (
                  rotate_button(self._previous_button, stacks))
        number = self._number + 1
        protocol, permit = HandProtocol.start(
            stacks, hand_id=f"{self.session_id}-{number}", button=button,
            small_blind=self.small_blind, big_blind=self.big_blind, seed=seed, deck=deck, salt=salt,
        )
        self._number = number
        self._protocol, self._permit = protocol, permit
        self.assert_invariants()
        return self.hand_id

    def submit(self, seat, response):
        receipt = self._active().submit(seat, response)
        self.assert_invariants()
        return receipt

    def _between(self):
        if self._protocol is not None:
            raise TableError("allowed only between settled hands")

    def _seat(self, seat):
        if type(seat) is not int or not 0 <= seat < len(self._seats):
            raise TableError("invalid seat")
        return self._seats[seat]

    def _occupant(self, seat, participant):
        existing = self._seat(seat)
        if existing is None or existing.participant != identifier(participant):
            raise TableError("stale participant/seat binding")
        return existing

    def join(self, seat, participant, chips):
        self._between()
        identifier(participant)
        positive(chips)
        if self._seat(seat) is not None or any(s and s.participant == participant for s in self._seats):
            raise TableError("occupied seat or participant already seated")
        self._seats[seat] = Seat(participant, chips)
        self._ledger.append(LedgerEntry("buy_in", seat, participant, chips))
        self.assert_invariants()

    def leave(self, seat, participant):
        self._between()
        occupant = self._occupant(seat, participant)
        self._seats[seat] = None
        self._ledger.append(LedgerEntry("cash_out", seat, participant, -occupant.stack))
        self.assert_invariants()
        return occupant.stack

    def rebuy(self, seat, participant, chips):
        self._between()
        occupant = self._occupant(seat, participant)
        positive(chips)
        self._seats[seat] = replace(occupant, stack=occupant.stack + chips)
        self._ledger.append(LedgerEntry("rebuy", seat, participant, chips))
        self.assert_invariants()

    def reconnect(self, seat, participant):
        """The same occupant returns between settled hands; no action is replayed.

        Disconnect reserves the slot and parks its balance in later hands
        until reconnect or explicit cash-out. Timeout alone does not park it.
        """
        self._between()
        occupant = self._occupant(seat, participant)
        if occupant.connected:
            raise TableError("seat already connected")
        self._seats[seat] = replace(occupant, connected=True)
        self.assert_invariants()

    def _matching_hand(self, seat, participant, hand_id):
        occupant = self._occupant(seat, participant)
        protocol = self._active()
        if hand_id != self.hand_id:
            raise TableError("stale hand ID")
        return occupant, protocol

    def disconnect(self, seat, participant, hand_id, request_id):
        occupant, protocol = self._matching_hand(seat, participant, hand_id)
        receipt = protocol.disconnect(seat, request_id)
        self._seats[seat] = replace(occupant, connected=False)
        self.assert_invariants()
        return receipt

    def timeout(self, seat, participant, hand_id, turn_id, request_id):
        _, protocol = self._matching_hand(seat, participant, hand_id)
        receipt = protocol.timeout(seat, turn_id, request_id)
        self.assert_invariants()
        return receipt

    def settle(self, hand_id):
        if hand_id != self.hand_id or self._protocol is None or not self.hand.complete:
            raise TableError("no completed matching hand to settle")
        result = self.hand.settlement
        for seat, stack in enumerate(self.hand.stacks):
            occupant = self._seats[seat]
            if self.hand.seated[seat] and occupant is not None:
                self._seats[seat] = replace(occupant, stack=stack)
        self._previous_button = self.hand.button
        self._protocol = self._permit = None
        self.assert_invariants()
        return result

    def assert_invariants(self):
        ids = [s.participant for s in self._seats if s is not None]
        if len(ids) != len(set(ids)) or any(s.stack < 0 for s in self._seats if s):
            raise AssertionError("invalid table seats")
        booked = sum(s.stack for s in self._seats if s)
        if self.hand is not None:
            self.hand.assert_invariants()
            live = sum(self.hand.stacks) + sum(self.hand.contributions)
            parked = sum(s.stack for i, s in enumerate(self._seats) if s and not self.hand.seated[i])
            if live + parked != booked:
                raise AssertionError("hand and between-hand balances differ")
        if sum(entry.chips for entry in self._ledger) != booked:
            raise AssertionError("table ledger does not reconcile")
