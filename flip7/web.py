"""A local web server for playing Flip 7 in a browser.

It holds one game in memory and only accepts requests from this computer.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from typing import Any

from .bots import choose_action
from .engine import Action, Assign, Event, Game, Hit, RoundResult, Stay

MAX_PLAYERS = 18
MAX_NAME_LENGTH = 20
MAX_BODY_BYTES = 64 * 1024
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


class BadRequest(ValueError):
    status = 400


class OutOfDate(BadRequest):
    """The request was made against an earlier state, such as a double click."""

    status = 409


class Table:
    """The current game, and which of its players the computer controls."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._game: Game | None = None
        self._bots: list[bool] = []
        self._game_number = 0

    def new_game(self, body: dict[str, Any], seed: int | None = None) -> dict[str, Any]:
        names, bots = _parse_players(body.get("players"))
        with self._lock:
            self._game = Game(names, seed=seed, dealer=len(names) - 1)
            self._bots = bots
            self._game_number += 1
            return self._state()

    def state(self) -> dict[str, Any]:
        with self._lock:
            return self._state()

    def act(self, body: dict[str, Any]) -> dict[str, Any]:
        """Apply a person's choice."""
        with self._lock:
            game = self._game_awaiting(body, bot=False)
            action = _parse_action(body)
            if action not in game.decision.options:
                raise BadRequest("That move isn't allowed right now.")
            return self._apply(game, action)

    def bot_step(self, body: dict[str, Any]) -> dict[str, Any]:
        """Let the computer player whose turn it is make one choice."""
        with self._lock:
            game = self._game_awaiting(body, bot=True)
            return self._apply(game, choose_action(game))

    def _apply(self, game: Game, action: Action) -> dict[str, Any]:
        seen = len(game.events)
        game.apply(action)
        return self._state(events_from=seen)

    def _turn_id(self) -> str:
        return f"{self._game_number}:{len(self._game.events)}"

    def _game_awaiting(self, body: dict[str, Any], *, bot: bool) -> Game:
        game = self._game
        if game is None or game.decision is None or body.get("turn") != self._turn_id():
            raise OutOfDate("The game has moved on.")
        if self._bots[game.decision.player] is not bot:
            raise BadRequest("It isn't that player's turn.")
        return game

    def _state(self, events_from: int = 0) -> dict[str, Any]:
        game = self._game
        if game is None:
            return {"game": None}
        view = game.view()
        for player, bot in zip(view["players"], self._bots):
            player["bot"] = bot
        return {
            "game": view,
            "turn": self._turn_id(),
            "events_from": events_from,
            "events": [_event(e) for e in game.events[events_from:]],
            "results": [_result(r) for r in game.results],
        }


def _parse_players(players: Any) -> tuple[list[str], list[bool]]:
    if not isinstance(players, list) or not 1 <= len(players) <= MAX_PLAYERS:
        raise BadRequest(f"Choose between 1 and {MAX_PLAYERS} players.")
    names, bots = [], []
    for player in players:
        name = player.get("name") if isinstance(player, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise BadRequest("Every player needs a name.")
        names.append(name.strip()[:MAX_NAME_LENGTH])
        bots.append(player.get("bot") is True)
    if len({name.casefold() for name in names}) < len(names):
        raise BadRequest("Give each player a different name.")
    return names, bots


def _parse_action(body: dict[str, Any]) -> Action:
    kind, target = body.get("action"), body.get("target")
    if kind == "hit":
        return Hit()
    if kind == "stay":
        return Stay()
    if kind == "assign" and type(target) is int:
        return Assign(target)
    raise BadRequest("Unknown move.")


def _event(event: Event) -> dict[str, Any]:
    return {
        "type": event.type.value,
        "player": event.player,
        "card": str(event.card) if event.card else None,
        "target": event.target,
        "value": event.value,
    }


def _result(result: RoundResult) -> dict[str, Any]:
    return {
        "round": result.number,
        "flip_7_player": result.flip_7_player,
        "players": [
            {
                "score": score,
                "total": total,
                "status": status.value,
                "numbers": [c.value for c in hand.numbers],
                "modifiers": [str(c) for c in hand.modifiers],
                "bust_card": hand.bust_card.value if hand.bust_card else None,
            }
            for score, total, status, hand in zip(
                result.scores, result.totals, result.statuses, result.hands
            )
        ],
    }


def create_server(port: int = 0, table: Table | None = None) -> ThreadingHTTPServer:
    """A server on this computer only. Port 0 picks a free port."""
    table = table or Table()
    page = files("flip7").joinpath("static/index.html").read_bytes()
    posts = {
        "/api/new": table.new_game,
        "/api/action": table.act,
        "/api/bot": table.bot_step,
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if not self._is_local():
                self._send_json(403, {"error": "Local requests only."})
            elif self.path == "/":
                self._send(200, "text/html; charset=utf-8", page)
            elif self.path == "/api/state":
                self._send_json(200, table.state())
            else:
                self._send_json(404, {"error": "Not found."})

        def do_POST(self) -> None:
            if not self._is_local():
                self._send_json(403, {"error": "Local requests only."})
                return
            handle = posts.get(self.path)
            if handle is None:
                self._send_json(404, {"error": "Not found."})
                return
            try:
                self._send_json(200, handle(self._read_json()))
            except BadRequest as error:
                self._send_json(error.status, {"error": str(error)})

        def _is_local(self) -> bool:
            """Reject other websites trying to reach this server via the browser."""
            host = self.headers.get("Host", "")
            origin = self.headers.get("Origin")
            return host.rsplit(":", 1)[0] in LOCAL_HOSTS and origin in (
                None,
                f"http://{host}",
            )

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY_BYTES:
                self.close_connection = True
                raise BadRequest("Invalid request size.")
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                raise BadRequest("Invalid JSON.") from None
            if not isinstance(body, dict):
                raise BadRequest("Invalid JSON.")
            return body

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            self._send(status, "application/json", json.dumps(data).encode())

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass  # keep the terminal quiet

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
