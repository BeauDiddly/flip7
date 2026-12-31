"""A local web server for playing, recording and reviewing Flip 7 in a browser.

It holds one game at a time and only accepts requests from this computer. Games
recorded from a real table are also saved to disk after every step.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import re
import signal
import threading
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from random import SystemRandom
from typing import Any

from .analysis import Analysis, analyze
from .bots import choose_action
from .cards import standard_deck
from .engine import Action, Event, Reveal, RoundResult
from .recording import Position, Recording, action_from_dict, action_to_dict

DEFAULT_GAMES_DIR = Path.home() / ".flip7" / "games"
MAX_PLAYERS = 18
MAX_NAME_LENGTH = 20
MAX_BODY_BYTES = 64 * 1024
MAX_LISTED_GAMES = 50
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
WORKERS = max(1, min(8, (os.cpu_count() or 2) - 1))
_CARD_ORDER = list(dict.fromkeys(standard_deck()))


class BadRequest(ValueError):
    status = 400


class OutOfDate(BadRequest):
    """The request was made against an earlier state, such as a double click."""

    status = 409


class Library:
    """Recorded games on disk, one JSON file each."""

    def __init__(self, directory: Path):
        self._directory = directory

    def new_id(self) -> str:
        base = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        names = [base, *(f"{base}_{n}" for n in range(2, 100))]
        return next(name for name in names if not self._path(name).exists())

    def save(self, game_id: str, recording: Recording) -> None:
        game = recording.game
        data = recording.to_dict()
        data["summary"] = {
            "round": game.round_number,
            "totals": [p.total for p in game.players],
            "winner": game.winner,
        }
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._path(game_id)
        # Replace the file in one step, so a crash can't leave half a game.
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(path)

    def load(self, game_id: Any) -> Recording:
        try:
            text = self._path(game_id).read_text(encoding="utf-8")
            return Recording.from_dict(json.loads(text))
        except (OSError, ValueError):
            raise BadRequest("That game can't be opened.") from None

    def list(self) -> list[dict[str, Any]]:
        """Newest first."""
        games = []
        for path in sorted(self._directory.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                games.append(
                    {"id": path.stem, "players": data["players"], **data["summary"]}
                )
            except (OSError, ValueError, KeyError, TypeError):
                continue  # not one of ours
            if len(games) == MAX_LISTED_GAMES:
                break
        return games

    def _path(self, game_id: Any) -> Path:
        if not isinstance(game_id, str) or not re.fullmatch(r"[\w-]{1,64}", game_id):
            raise BadRequest("Unknown game.")
        return self._directory / f"{game_id}.json"


@dataclass
class _Session:
    """The open game."""

    recording: Recording
    bots: list[bool]
    saved_as: str | None  # recorded games only


class Table:
    """The open game, which of its players the computer controls, and analysis."""

    def __init__(self, games_dir: Path = DEFAULT_GAMES_DIR) -> None:
        self._lock = threading.Lock()
        self._library = Library(games_dir)
        self._session: _Session | None = None
        self._revision = 0  # changes with every step, so stale requests are caught
        self._workers: ProcessPoolExecutor | None = None
        self._analyses: dict[tuple[Action, ...], dict[str, Any]] = {}

    def close(self) -> None:
        if self._workers is not None:
            self._workers.shutdown(cancel_futures=True)

    # --- Starting and opening games ---

    def new_game(self, body: dict[str, Any]) -> dict[str, Any]:
        names, bots = _parse_players(body.get("players"))
        with self._lock:
            if body.get("record") is not True:
                seed = SystemRandom().getrandbits(64)
                recording = Recording(names, dealer=len(names) - 1, seed=seed)
                return self._open(_Session(recording, bots, None))
            dealer = body.get("dealer")
            if type(dealer) is not int or not 0 <= dealer < len(names):
                raise BadRequest("Choose who deals first.")
            people = [False] * len(names)
            session = _Session(
                Recording(names, dealer=dealer), people, self._library.new_id()
            )
            return self._open(session)

    def open_game(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            recording = self._library.load(body.get("id"))
            people = [False] * len(recording.players)
            return self._open(_Session(recording, people, body["id"]))

    def saved_games(self) -> dict[str, Any]:
        return {"games": self._library.list()}

    def _open(self, session: _Session) -> dict[str, Any]:
        self._session = session
        self._analyses.clear()
        self._revision += 1
        return self._state()

    # --- Playing and recording ---

    def state(self) -> dict[str, Any]:
        with self._lock:
            return self._state()

    def act(self, body: dict[str, Any]) -> dict[str, Any]:
        """Apply a person's choice, or a card drawn from a real deck."""
        with self._lock:
            session = self._session_awaiting(body, bot=False)
            recording = session.recording
            seen = len(recording.game.events)
            try:
                action = action_from_dict(body)
                if isinstance(action, Reveal):
                    recording.draw(action.card)
                else:
                    recording.apply(action)
            except ValueError:
                raise BadRequest("That move isn't allowed right now.") from None
            return self._changed(seen)

    def bot_step(self, body: dict[str, Any]) -> dict[str, Any]:
        """Let the computer player whose turn it is make one choice."""
        with self._lock:
            recording = self._session_awaiting(body, bot=True).recording
            seen = len(recording.game.events)
            recording.apply(choose_action(recording.game))
            return self._changed(seen)

    def undo(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            session = self._current(body)
            if session.saved_as is None or not session.recording.actions:
                raise BadRequest("There is nothing to undo.")
            session.recording.undo()
            return self._changed(0)

    def _changed(self, events_from: int) -> dict[str, Any]:
        self._revision += 1
        session = self._session
        if session.saved_as is not None:
            try:
                self._library.save(session.saved_as, session.recording)
            except OSError as error:
                state = self._state(events_from)
                state["warning"] = f"This game couldn't be saved: {error.strerror}."
                return state
        return self._state(events_from)

    def _current(self, body: dict[str, Any]) -> _Session:
        if self._session is None or body.get("turn") != str(self._revision):
            raise OutOfDate("The game has moved on.")
        return self._session

    def _session_awaiting(self, body: dict[str, Any], *, bot: bool) -> _Session:
        session = self._current(body)
        decision = session.recording.game.decision
        if decision is None:
            raise OutOfDate("The game is over.")
        if session.bots[decision.player] is not bot:
            raise BadRequest("It isn't that player's turn.")
        return session

    def _state(self, events_from: int = 0) -> dict[str, Any]:
        if self._session is None:
            return {"game": None}
        recording = self._session.recording
        game = recording.game
        view = game.view()
        for player, bot in zip(view["players"], self._session.bots):
            player["bot"] = bot
        drawable = game.drawable_cards() if recording.is_manual else {}
        return {
            "game": view,
            "turn": str(self._revision),
            "recorded": recording.is_manual,
            "step": len(recording.actions),
            "cards": [
                {"card": str(card), "left": drawable[card]} for card in _CARD_ORDER
            ]
            if recording.is_manual
            else [],
            "events_from": events_from,
            "events": [_event(e) for e in game.events[events_from:]],
            "results": [_result(r) for r in game.results],
        }

    # --- Analysis ---

    def positions(self, body: dict[str, Any]) -> dict[str, Any]:
        """Every choice made so far, for a review."""
        with self._lock:
            positions = self._current(body).recording.positions()
        return {"positions": [_position(p) for p in positions], "workers": WORKERS}

    def analyze(self, body: dict[str, Any]) -> dict[str, Any]:
        """Find the best move after `step` actions. This can take a few seconds."""
        with self._lock:
            recording = self._current(body).recording
            step = body.get("step")
            if type(step) is not int or not 0 <= step <= len(recording.actions):
                raise BadRequest("Unknown position.")
            key = tuple(recording.actions[:step])
            if key in self._analyses:
                return self._analyses[key]
            game = recording.game_at(step)
            decision = game.decision
            if decision is None or decision.kind == "reveal" or len(game.players) < 2:
                raise BadRequest("There is no choice to analyze here.")
            if self._workers is None:
                # Separate processes, because the search keeps a processor busy.
                self._workers = ProcessPoolExecutor(
                    WORKERS,
                    mp_context=multiprocessing.get_context("spawn"),
                    initializer=_ignore_interrupts,
                )
            future = self._workers.submit(analyze, game)
        result = _analysis(future.result())
        with self._lock:
            if body["turn"] == str(self._revision):
                self._analyses[key] = result
        return result


def _ignore_interrupts() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the server handles Ctrl+C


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


def _position(position: Position) -> dict[str, Any]:
    return {
        "step": position.index,
        "round": position.round_number,
        "player": position.player,
        "card": str(position.card) if position.card else None,
        "chosen": action_to_dict(position.chosen),
        "players": position.view["players"],
        "dealer": position.view["dealer"],
    }


def _analysis(analysis: Analysis) -> dict[str, Any]:
    return {
        "player": analysis.player,
        "options": [
            {
                **action_to_dict(option.action),
                "win_chance": option.win_chance,
                "margin": option.margin,
                "round_score": option.round_score,
            }
            for option in analysis.options
        ],
        "close": analysis.is_close,
        "points_only": action_to_dict(analysis.points_only),
        "bust_chance": analysis.bust_chance,
        "win_chances": analysis.win_chances,
    }


class _Server(ThreadingHTTPServer):
    table: Table

    def server_close(self) -> None:
        super().server_close()
        self.table.close()


def create_server(port: int = 0, table: Table | None = None) -> ThreadingHTTPServer:
    """A server on this computer only. Port 0 picks a free port."""
    table = table or Table()
    gets = {"/api/state": table.state, "/api/games": table.saved_games}
    page = files("flip7").joinpath("static/index.html").read_bytes()
    posts = {
        "/api/new": table.new_game,
        "/api/action": table.act,
        "/api/bot": table.bot_step,
        "/api/undo": table.undo,
        "/api/open": table.open_game,
        "/api/positions": table.positions,
        "/api/analyze": table.analyze,
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if not self._is_local():
                self._send_json(403, {"error": "Local requests only."})
            elif self.path == "/":
                self._send(200, "text/html; charset=utf-8", page)
            elif self.path in gets:
                self._send_json(200, gets[self.path]())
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

    server = _Server(("127.0.0.1", port), Handler)
    server.table = table
    return server
