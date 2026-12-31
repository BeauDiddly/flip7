"""The Flip 7 rules engine.

`Game` is a state machine. It plays forward by itself until a player has to
choose something, then exposes that choice as `game.decision`. Pass one of
`game.decision.options` to `game.apply()` to continue.

"Case N" in comments refers to the Flip 7 FAQ, version 1.5.
"""

from __future__ import annotations

import random
from collections import Counter, deque
from dataclasses import dataclass, field
from enum import Enum
from itertools import chain
from typing import Any, Iterable, Sequence

from .cards import Card, Hand, Kind, standard_deck

WINNING_SCORE = 200
MAX_PLAYERS_PER_DECK = 18


class IllegalAction(ValueError):
    """The action is not one of the current decision's options."""


# --- Actions and decisions ---------------------------------------------------


@dataclass(frozen=True)
class Hit:
    pass


@dataclass(frozen=True)
class Stay:
    pass


@dataclass(frozen=True)
class Assign:
    """Give the action card being decided on to the player at index `target`."""

    target: int


@dataclass(frozen=True)
class Reveal:
    """Say which card was drawn from a real deck (manual games only)."""

    card: Card


@dataclass(frozen=True)
class Reshuffle:
    """Shuffle the discards back in early (manual games only, at any time)."""


Action = Hit | Stay | Assign | Reveal | Reshuffle


@dataclass(frozen=True)
class Decision:
    player: int  # index of the player who must choose
    options: tuple[Action, ...]
    card: Card | None = None  # the card to assign, if that is the decision

    @property
    def kind(self) -> str:
        """"assign", "hit_or_stay", or "reveal" when a manual game needs a card."""
        if self.card is not None:
            return "assign"
        return "reveal" if isinstance(self.options[0], Reveal) else "hit_or_stay"


# --- Events ------------------------------------------------------------------


class EventType(Enum):
    ROUND_STARTED = "round_started"  # player = dealer, value = round number
    RESHUFFLED = "reshuffled"  # value = size of the new draw pile
    CARD_DRAWN = "card_drawn"
    SET_ASIDE = "set_aside"  # Freeze / Flip Three found during a Flip Three
    CARD_ASSIGNED = "card_assigned"  # player gave card to target
    CARD_DISCARDED = "card_discarded"  # an action card discarded without effect
    SECOND_CHANCE_USED = "second_chance_used"  # card = the duplicate avoided
    FLIP_THREE_STARTED = "flip_three_started"
    STAYED = "stayed"
    FROZEN = "frozen"
    BUSTED = "busted"
    FLIP_7 = "flip_7"
    OUT_OF_CARDS = "out_of_cards"  # nothing useful left to draw; round ends
    ROUND_ENDED = "round_ended"  # value = round number; see Game.results
    GAME_ENDED = "game_ended"  # player = winner, value = winning total


@dataclass(frozen=True)
class Event:
    type: EventType
    player: int | None = None
    card: Card | None = None
    target: int | None = None
    value: int | None = None


# --- State -------------------------------------------------------------------


class Status(Enum):
    ACTIVE = "active"
    STAYED = "stayed"
    FROZEN = "frozen"
    BUSTED = "busted"


@dataclass
class Player:
    name: str
    total: int = 0
    hand: Hand = field(default_factory=Hand)
    status: Status = Status.ACTIVE
    resolved_flip_three: bool = False  # this round


@dataclass(frozen=True)
class RoundResult:
    number: int
    dealer: int
    scores: tuple[int, ...]  # points earned this round, by player index
    totals: tuple[int, ...]  # running totals after this round
    hands: tuple[Hand, ...]
    statuses: tuple[Status, ...]
    flip_7_player: int | None


@dataclass
class _FlipThree:
    player: int
    card: Card
    remaining: int = 3
    set_aside: list[Card] = field(default_factory=list)


class Game:
    """A full game of Flip 7.

    players: names, in clockwise order.
    seed:    makes shuffles reproducible.
    dealer:  index of the first dealer. The player after them is dealt to first.
    decks:   number of 94-card decks; by default one per 18 players.
    deck:    an exact draw pile (first item is drawn first), used unshuffled
             in place of `decks`. Meant for tests.
    manual:  follow a game played with real cards. Whenever a card is drawn the
             game asks for a `Reveal` instead of drawing one itself.
    """

    def __init__(
        self,
        players: Sequence[str],
        *,
        seed: int | None = None,
        dealer: int = 0,
        decks: int | None = None,
        deck: Iterable[Card] | None = None,
        manual: bool = False,
    ):
        if not players:
            raise ValueError("at least one player is required")
        if not 0 <= dealer < len(players):
            raise ValueError("dealer must be a player index")
        if decks is not None and decks < 1:
            raise ValueError("decks must be at least 1")

        self.players = [Player(name) for name in players]
        self.dealer = dealer
        self.manual = manual
        self.round_number = 0
        self.decision: Decision | None = None
        self.winner: int | None = None
        self.events: list[Event] = []
        self.results: list[RoundResult] = []

        self._rng = random.Random(seed)
        self._discard: list[Card] = []
        if deck is not None:
            self._draw_pile = list(deck)[::-1]  # top of the pile is the end
            if not self._draw_pile:
                raise ValueError("deck must not be empty")
        else:
            if decks is None:
                decks = (len(players) - 1) // MAX_PLAYERS_PER_DECK + 1
            self._draw_pile = standard_deck() * decks
            self._rng.shuffle(self._draw_pile)

        self._start_round()
        self._run()

    # --- Public interface ----------------------------------------------------

    @property
    def is_over(self) -> bool:
        return self.winner is not None

    @property
    def draw_pile_size(self) -> int:
        return len(self._draw_pile)

    @property
    def discard_pile(self) -> tuple[Card, ...]:
        return tuple(self._discard)

    def unseen_cards(self) -> Counter[Card]:
        """How many of each card the draw pile holds, but not their order.

        This is public: a player could work it out by counting cards.
        """
        return Counter(self._draw_pile)

    def drawable_cards(self) -> Counter[Card]:
        """What the next card could be. Empty if the round is out of cards."""
        if self._is_out_of_cards():
            return Counter()
        return Counter(self._draw_pile or self._discard)

    def active_players(self) -> list[int]:
        return [i for i, p in enumerate(self.players) if p.status is Status.ACTIVE]

    def apply(self, action: Action) -> list[Event]:
        """Make the pending choice, play on to the next one, and return what happened."""
        decision = self.decision
        if decision is None:
            raise IllegalAction("the game is over")
        if isinstance(action, Reshuffle) and self.manual:
            return self._reshuffle_early()
        if action not in decision.options:
            raise IllegalAction(f"{action} is not one of {decision.options}")

        first_new_event = len(self.events)
        self.decision = None
        if isinstance(action, Assign):
            self._assign(action.target)
        elif isinstance(action, Hit):
            self._flip(decision.player)
        elif isinstance(action, Reveal):
            self._draw_pile.remove(action.card)
            self._receive(decision.player, action.card)
        else:
            self.players[decision.player].status = Status.STAYED
            self._emit(EventType.STAYED, decision.player)
        self._run()
        return self.events[first_new_event:]

    def view(self) -> dict[str, Any]:
        """Everything visible at the table, as JSON-serialisable data.

        The order of the draw pile is hidden, so this is safe to hand to
        clients and bots.
        """
        decision = None
        if self.decision is not None:
            targets = [a.target for a in self.decision.options if isinstance(a, Assign)]
            decision = {
                "player": self.decision.player,
                "type": self.decision.kind,
                "card": str(self.decision.card) if self.decision.card else None,
                "targets": targets,
                "can_stay": Stay() in self.decision.options,
            }
        flip_three = None
        if self._flip_three is not None:
            flip_three = {
                "player": self._flip_three.player,
                "remaining": self._flip_three.remaining,
                "set_aside": [str(c) for c in self._flip_three.set_aside],
            }
        return {
            "round": self.round_number,
            "dealer": self.dealer,
            "players": [
                {
                    "name": p.name,
                    "total": p.total,
                    "status": p.status.value,
                    "numbers": [c.value for c in p.hand.numbers],
                    "modifiers": [str(c) for c in p.hand.modifiers],
                    "second_chance": p.hand.second_chance is not None,
                    "bust_card": p.hand.bust_card.value if p.hand.bust_card else None,
                    "round_score": p.hand.score(),
                }
                for p in self.players
            ],
            "flip_three": flip_three,
            "pending_effects": [
                {"card": str(card), "target": target} for card, target in self._effects
            ],
            "draw_pile_size": self.draw_pile_size,
            "discard_pile": [str(c) for c in self._discard],
            "decision": decision,
            "winner": self.winner,
        }

    # --- Main loop -----------------------------------------------------------

    def _run(self) -> None:
        """Play forward until a player must choose or the game ends."""
        while self.decision is None and not self.is_over:
            if self._round_over or not self.active_players():
                self._end_round()
            elif self._to_assign:
                self._offer_assignment()
            elif self._flip_three is not None:
                self._continue_flip_three(self._flip_three)
            elif self._effects:
                self._take_effect(*self._effects.popleft())
            else:
                self._next_turn()

    def _start_round(self) -> None:
        self.round_number += 1
        for player in self.players:
            player.hand = Hand()
            player.status = Status.ACTIVE
            player.resolved_flip_three = False

        self._round_over = False
        self._flip_7_player: int | None = None
        # Players not yet reached in the initial deal, starting left of the dealer.
        n = len(self.players)
        self._to_deal = deque((self.dealer + 1 + i) % n for i in range(n))
        # Whose turn it was last. It does not move while action cards resolve, so
        # play continues from whoever was dealt the card (Case 19).
        self._turn = self.dealer

        # Action cards wait in _to_assign for an owner, then in _effects to
        # happen. Everything in _to_assign gets an owner before any effect
        # happens, and effects happen in the order assigned (Case 16).
        self._to_assign: deque[Card] = deque()
        self._assigner = self.dealer
        self._effects: deque[tuple[Card, int]] = deque()
        self._flip_three: _FlipThree | None = None
        self._emit(EventType.ROUND_STARTED, self.dealer, value=self.round_number)

    def _next_turn(self) -> None:
        if self._to_deal:
            player = self._to_deal.popleft()
            if self.players[player].status is not Status.ACTIVE:
                return  # frozen or busted before being dealt to (Case 2)
            self._turn = player
            if not self.players[player].resolved_flip_three:
                self._flip(player)
                return
            # Already dealt cards by a Flip Three: the initial card is optional
            # (Case 18), so fall through to hit-or-stay.
        else:
            n = len(self.players)
            order = ((self._turn + i) % n for i in range(1, n + 1))
            self._turn = next(
                i for i in order if self.players[i].status is Status.ACTIVE
            )

        # You may only stay with at least one card in front of you.
        can_stay = bool(self.players[self._turn].hand.cards())
        options = (Hit(), Stay()) if can_stay else (Hit(),)
        self.decision = Decision(self._turn, options)

    def _end_round(self) -> None:
        scores = tuple(p.hand.score() for p in self.players)
        for player, score in zip(self.players, scores):
            player.total += score
        self.results.append(
            RoundResult(
                number=self.round_number,
                dealer=self.dealer,
                scores=scores,
                totals=tuple(p.total for p in self.players),
                hands=tuple(p.hand for p in self.players),
                statuses=tuple(p.status for p in self.players),
                flip_7_player=self._flip_7_player,
            )
        )
        self._emit(EventType.ROUND_ENDED, value=self.round_number)

        for player in self.players:
            self._discard += player.hand.cards()
        self._discard += self._to_assign
        self._discard += [card for card, _ in self._effects]
        self._to_assign.clear()
        self._effects.clear()
        self._discard_flip_three()

        # A tie for the lead at 200+ means another round for everyone (Case 9).
        best = max(p.total for p in self.players)
        leaders = [i for i, p in enumerate(self.players) if p.total == best]
        if best >= WINNING_SCORE and len(leaders) == 1:
            self.winner = leaders[0]
            self._emit(EventType.GAME_ENDED, self.winner, value=best)
        else:
            self.dealer = (self.dealer + 1) % len(self.players)
            self._start_round()

    # --- Drawing cards -------------------------------------------------------

    def _reshuffle(self) -> None:
        """Shuffle the discards in. Cards in front of players stay there."""
        self._draw_pile += self._discard
        self._discard = []
        self._rng.shuffle(self._draw_pile)
        self._emit(EventType.RESHUFFLED, value=len(self._draw_pile))

    def _reshuffle_early(self) -> list[Event]:
        first_new_event = len(self.events)
        self._reshuffle()
        if self.decision.kind == "reveal":
            self._ask_for_card(self.decision.player)  # more cards are possible now
        return self.events[first_new_event:]

    def _ask_for_card(self, index: int) -> None:
        cards = sorted(set(self._draw_pile), key=lambda c: (c.kind.value, c.value))
        self.decision = Decision(index, tuple(Reveal(card) for card in cards))

    def _is_out_of_cards(self) -> bool:
        """Whether nothing can be drawn that could change anything this round.

        With many players nearly every card can be in front of someone. If only
        Flip Threes and unusable Second Chances still circulate, they would be
        drawn, discarded and reshuffled forever.
        """
        if not self._draw_pile and not self._discard:
            return True
        second_chance_usable = any(
            self.players[i].hand.second_chance is None for i in self.active_players()
        )
        inert = {Kind.FLIP_THREE}
        if not second_chance_usable:
            inert.add(Kind.SECOND_CHANCE)
        set_aside = self._flip_three.set_aside if self._flip_three else []
        assigned = (card for card, _ in self._effects)
        circulating = chain(self._draw_pile, self._discard, set_aside, assigned)
        return all(card.kind in inert for card in circulating)

    def _flip(self, index: int) -> None:
        """Deal one card to a player."""
        if self._is_out_of_cards():
            # The rules don't cover this; end the round and let everyone score
            # what they have.
            self._emit(EventType.OUT_OF_CARDS, index)
            self._round_over = True
            return
        if not self._draw_pile:
            self._reshuffle()
        if self.manual:
            self._ask_for_card(index)
        else:
            self._receive(index, self._draw_pile.pop())

    def _receive(self, index: int, card: Card) -> None:
        """Handle a card just dealt to a player."""
        self._emit(EventType.CARD_DRAWN, index, card)
        hand = self.players[index].hand
        if card.kind is Kind.NUMBER:
            self._receive_number(index, card)
        elif card.kind in (Kind.PLUS, Kind.TIMES_TWO):
            hand.modifiers.append(card)
        elif card.kind is Kind.SECOND_CHANCE:
            # Handled at once, even during a Flip Three (Cases 23 and 24).
            if hand.second_chance is None:
                hand.second_chance = card
            else:
                self._to_assign.append(card)
                self._assigner = index
        elif self._flip_three is not None:
            self._flip_three.set_aside.append(card)  # Cases 14 and 15
            self._emit(EventType.SET_ASIDE, index, card)
        else:
            self._to_assign.append(card)
            self._assigner = index

    def _receive_number(self, index: int, card: Card) -> None:
        player = self.players[index]
        if not player.hand.has_number(card.value):
            player.hand.numbers.append(card)
            if player.hand.is_flip_7():
                self._flip_7_player = index
                self._round_over = True
                self._emit(EventType.FLIP_7, index)
        elif player.hand.second_chance is not None:
            self._discard += [player.hand.second_chance, card]
            player.hand.second_chance = None
            self._emit(EventType.SECOND_CHANCE_USED, index, card)
        else:
            player.hand.bust_card = card
            player.status = Status.BUSTED
            self._emit(EventType.BUSTED, index, card)

    # --- Action cards --------------------------------------------------------

    def _offer_assignment(self) -> None:
        card = self._to_assign[0]
        targets = self.active_players()
        if card.kind is Kind.SECOND_CHANCE:
            # Only to someone without one; this also excludes the assigner (Case 8).
            targets = [i for i in targets if self.players[i].hand.second_chance is None]

        if not targets:
            self._discard_unused(self._to_assign.popleft(), self._assigner)
        elif len(targets) == 1:
            self._assign(targets[0])  # no choice to make
        else:
            options = tuple(Assign(i) for i in targets)
            self.decision = Decision(self._assigner, options, card)

    def _assign(self, target: int) -> None:
        card = self._to_assign.popleft()
        self._emit(EventType.CARD_ASSIGNED, self._assigner, card, target=target)
        if card.kind is Kind.SECOND_CHANCE:
            self.players[target].hand.second_chance = card
        else:
            self._effects.append((card, target))

    def _take_effect(self, card: Card, target: int) -> None:
        player = self.players[target]
        if player.status is not Status.ACTIVE:
            # Frozen or busted since the card was assigned (Case 16a-c).
            self._discard_unused(card, target)
        elif card.kind is Kind.FREEZE:
            player.hand.freeze = card
            player.status = Status.FROZEN
            self._emit(EventType.FROZEN, target, card)
        else:
            player.resolved_flip_three = True
            self._flip_three = _FlipThree(target, card)
            self._emit(EventType.FLIP_THREE_STARTED, target, card)

    def _continue_flip_three(self, flip_three: _FlipThree) -> None:
        if self.players[flip_three.player].status is Status.BUSTED:
            self._discard_flip_three()  # along with anything set aside
        elif flip_three.remaining > 0:
            flip_three.remaining -= 1
            self._flip(flip_three.player)
        elif flip_three.set_aside:
            self._to_assign.extend(flip_three.set_aside)
            self._assigner = flip_three.player
            flip_three.set_aside = []
        else:
            self._discard_flip_three()

    def _discard_flip_three(self) -> None:
        if self._flip_three is not None:
            self._discard += [self._flip_three.card, *self._flip_three.set_aside]
            self._flip_three = None

    def _discard_unused(self, card: Card, player: int) -> None:
        self._discard.append(card)
        self._emit(EventType.CARD_DISCARDED, player, card)

    def _emit(
        self,
        type: EventType,
        player: int | None = None,
        card: Card | None = None,
        *,
        target: int | None = None,
        value: int | None = None,
    ) -> None:
        self.events.append(Event(type, player, card, target, value))
