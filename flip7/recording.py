"""A game stored as its setup plus every action, so it can be undone, saved,
and replayed to any point."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from .cards import Card, standard_deck
from .engine import (
    Action,
    Assign,
    Event,
    Game,
    Hit,
    IllegalAction,
    Reshuffle,
    Reveal,
    Stay,
)

_FORMAT = 1
_CARDS = {str(card): card for card in standard_deck()}
_SIMPLE_ACTIONS = {"hit": Hit(), "stay": Stay(), "reshuffle": Reshuffle()}


@dataclass(frozen=True)
class Position:
    """A moment where a player had a real choice."""

    index: int  # actions taken before this one; see Recording.game_at
    round_number: int
    player: int
    card: Card | None  # the card being assigned, if any
    chosen: Action
    view: dict[str, Any]


class Recording:
    """A game in progress or finished.

    With no seed the game is played with real cards: it asks for each one with a
    `Reveal` decision, or use `draw()`.
    """

    def __init__(
        self,
        players: Sequence[str],
        *,
        dealer: int = 0,
        seed: int | None = None,
        actions: Iterable[Action] = (),
    ):
        self.players = tuple(players)
        self.dealer = dealer
        self.seed = seed
        self.actions: list[Action] = []
        self.game = self._new_game()
        for action in actions:
            self.apply(action)

    @property
    def is_manual(self) -> bool:
        return self.seed is None

    def apply(self, action: Action) -> list[Event]:
        events = self.game.apply(action)
        self.actions.append(action)
        return events

    def draw(self, card: Card) -> None:
        """Record a card from the real deck, hitting first if it was a choice."""
        if card not in self.game.drawable_cards():
            raise IllegalAction(f"there is no {card} left in the deck")
        if self.game.decision is not None and self.game.decision.kind == "hit_or_stay":
            self.apply(Hit())
        self.apply(Reveal(card))

    def undo(self) -> None:
        """Take back the last action, and the hit along with the card it drew."""
        if not self.actions:
            raise IllegalAction("there is nothing to undo")
        undone = self.actions.pop()
        if isinstance(undone, Reveal) and self.actions and self.actions[-1] == Hit():
            self.actions.pop()
        self.game = self.game_at(len(self.actions))

    def game_at(self, index: int) -> Game:
        """The game as it was after `index` actions."""
        if not 0 <= index <= len(self.actions):
            raise IndexError("no such point in this game")
        game = self._new_game()
        for action in self.actions[:index]:
            game.apply(action)
        return game

    def positions(self) -> list[Position]:
        """Every point so far where a player had more than one option."""
        game = self._new_game()
        positions = []
        for index, action in enumerate(self.actions):
            decision = game.decision
            if (
                decision.kind != "reveal"
                and len(decision.options) > 1
                and not isinstance(action, Reshuffle)
            ):
                positions.append(
                    Position(
                        index=index,
                        round_number=game.round_number,
                        player=decision.player,
                        card=decision.card,
                        chosen=action,
                        view=game.view(),
                    )
                )
            game.apply(action)
        return positions

    def to_dict(self) -> dict[str, Any]:
        """JSON-serialisable data for `from_dict`."""
        return {
            "format": _FORMAT,
            "players": list(self.players),
            "dealer": self.dealer,
            "seed": self.seed,
            "actions": [action_to_dict(action) for action in self.actions],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Recording:
        """Raises ValueError if the data isn't a valid recording."""
        try:
            if data["format"] != _FORMAT:
                raise ValueError("unknown recording format")
            return cls(
                data["players"],
                dealer=data["dealer"],
                seed=data["seed"],
                actions=[action_from_dict(action) for action in data["actions"]],
            )
        except (KeyError, TypeError) as error:
            raise ValueError("not a valid recording") from error

    def _new_game(self) -> Game:
        return Game(
            self.players, dealer=self.dealer, seed=self.seed, manual=self.is_manual
        )


def action_to_dict(action: Action) -> dict[str, Any]:
    if isinstance(action, Assign):
        return {"action": "assign", "target": action.target}
    if isinstance(action, Reveal):
        return {"action": "card", "card": str(action.card)}
    return {"action": type(action).__name__.lower()}


def action_from_dict(data: dict[str, Any]) -> Action:
    kind = data.get("action")
    if kind in _SIMPLE_ACTIONS:
        return _SIMPLE_ACTIONS[kind]
    if kind == "assign" and type(data.get("target")) is int:
        return Assign(data["target"])
    if kind == "card" and data.get("card") in _CARDS:
        return Reveal(_CARDS[data["card"]])
    raise ValueError("unknown action")
