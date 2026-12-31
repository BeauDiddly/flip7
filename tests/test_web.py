import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from flip7.web import Table, create_server

PLAYERS = [{"name": "Ann", "bot": False}, {"name": "Bo", "bot": True}, {"name": "Cy", "bot": True}]


class Web(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.games = Path(folder.name) / "games"
        self.server = create_server(table=Table(self.games))
        self.port = self.server.server_address[1]
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            data = body if body is None or isinstance(body, str) else json.dumps(body)
            connection.request("GET" if body is None else "POST", path, data, headers or {})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def call(self, path, body=None, expect=200, headers=None):
        status, data = self.request(path, body, headers)
        self.assertEqual(status, expect, data)
        return json.loads(data)

    def test_page_and_empty_state(self):
        status, page = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>Flip 7", page)
        self.assertEqual(self.call("/api/state"), {"game": None})
        self.call("/../engine.py", expect=404)

    def test_full_game(self):
        state = self.call("/api/new", {"players": PLAYERS})
        count = len(state["events"])
        while state["game"]["winner"] is None:
            decision, turn = state["game"]["decision"], state["turn"]
            if state["game"]["players"][decision["player"]]["bot"]:
                state = self.call("/api/bot", {"turn": turn})
            elif decision["type"] == "assign":
                move = {"action": "assign", "target": decision["targets"][-1]}
                state = self.call("/api/action", {"turn": turn, **move})
            else:
                score = state["game"]["players"][0]["round_score"]
                move = "stay" if decision["can_stay"] and score >= 20 else "hit"
                state = self.call("/api/action", {"turn": turn, "action": move})
            self.assertEqual(state["events_from"], count)
            count += len(state["events"])
        self.assertEqual(len(self.call("/api/state")["events"]), count)
        self.call("/api/bot", {"turn": state["turn"]}, expect=409)

    def test_rejects_bad_moves(self):
        everyone = [{**p, "bot": False} for p in PLAYERS]
        state = self.call("/api/new", {"players": everyone})
        turn = state["turn"]
        self.call("/api/action", {"turn": "0:0", "action": "hit"}, expect=409)
        self.call("/api/bot", {"turn": turn}, expect=400)
        for move in ({}, {"action": "assign", "target": 99}, {"action": "assign", "target": "0"}):
            self.call("/api/action", {"turn": turn, **move}, expect=400)
        self.assertEqual(self.call("/api/state")["turn"], turn)

    def test_rejects_bad_setup(self):
        for players in (None, [], [{"name": " "}], ["x"], [PLAYERS[0]] * 2, PLAYERS * 7):
            self.call("/api/new", {"players": players}, expect=400)
        self.call("/api/new", "not json", expect=400)
        self.call("/api/new", "[]", expect=400)

    def record(self, *moves, names=("Ann", "Bo", "Cy")):
        """Start recording and apply moves: a card, "stay", or a target index."""
        players = [{"name": name} for name in names]
        state = self.call("/api/new", {"players": players, "record": True, "dealer": 2})
        for move in moves:
            state = self.move(state, move)
        return state

    def move(self, state, move, expect=200):
        if move == "stay":
            body = {"action": "stay"}
        elif isinstance(move, int):
            body = {"action": "assign", "target": move}
        else:
            body = {"action": "card", "card": move}
        return self.call("/api/action", {"turn": state["turn"], **body}, expect)

    def test_record_undo_and_reopen(self):
        state = self.record("5", "6", "Freeze", 0)
        self.assertEqual(state["game"]["players"][0]["status"], "frozen")
        left = {c["card"]: c["left"] for c in state["cards"]}
        self.assertEqual((left["5"], left["6"], left["Freeze"]), (4, 5, 2))

        state = self.move(state, "7")  # Bo hits and draws a 7 in one step
        self.assertEqual(state["game"]["players"][1]["numbers"], [6, 7])
        state = self.call("/api/undo", {"turn": state["turn"]})
        self.assertEqual(state["game"]["players"][1]["numbers"], [6])
        self.assertEqual(state["game"]["decision"]["type"], "hit_or_stay")

        (saved,) = self.call("/api/games")["games"]
        self.assertEqual(saved["players"], ["Ann", "Bo", "Cy"])
        self.record("1", names=("Someone", "Else", "Here"))
        reopened = self.call("/api/open", {"id": saved["id"]})
        self.assertEqual(reopened["game"], state["game"])

    def test_recording_rejects_impossible_cards(self):
        state = self.record("0")
        self.move(state, "0", expect=400)
        self.move(state, "13", expect=400)
        self.assertEqual(self.call("/api/state")["turn"], state["turn"])

    def test_only_recorded_games_are_saved_or_undone(self):
        everyone = [{**p, "bot": False} for p in PLAYERS]
        state = self.call("/api/new", {"players": everyone})
        self.call("/api/undo", {"turn": state["turn"]}, expect=400)
        self.move(state, "5", expect=400)
        self.assertEqual(self.call("/api/games"), {"games": []})

    def test_open_stays_inside_the_games_folder(self):
        self.record("5")
        (self.games.parent / "secret.json").write_text("{}")
        for game_id in ("../secret", "missing", "", None, 5):
            self.call("/api/open", {"id": game_id}, expect=400)

    def test_ignores_damaged_files(self):
        self.record("5")
        (self.games / "broken.json").write_text("{")
        (self.games / "other.json").write_text("[]")
        self.assertEqual(len(self.call("/api/games")["games"]), 1)
        self.call("/api/open", {"id": "broken"}, expect=400)
        self.call("/api/open", {"id": "other"}, expect=400)

    def test_review(self):
        state = self.record("5", "6", "7", "8", "stay")
        turn = state["turn"]
        positions = self.call("/api/positions", {"turn": turn})["positions"]
        self.assertEqual([p["chosen"]["action"] for p in positions], ["hit", "stay"])
        self.assertEqual(positions[1]["players"][1]["numbers"], [6])
        analysis = self.call("/api/analyze", {"turn": turn, "step": positions[1]["step"]})
        self.assertEqual(analysis["player"], 1)
        self.assertEqual(analysis["options"][0]["action"], "hit")
        self.call("/api/analyze", {"turn": turn, "step": 0}, expect=400)
        self.call("/api/analyze", {"turn": turn, "step": 99}, expect=400)
        self.call("/api/analyze", {"turn": "0", "step": 3}, expect=409)

    def test_rejects_other_sites(self):
        body = {"players": PLAYERS}
        self.call("/api/new", body, 403, {"Origin": "http://evil.example"})
        self.call("/api/state", None, 403, {"Host": "evil.example"})
        self.call("/api/new", body, 200, {"Origin": f"http://127.0.0.1:{self.port}"})


if __name__ == "__main__":
    unittest.main()
