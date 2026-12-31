import http.client
import json
import threading
import unittest

from flip7.web import create_server

PLAYERS = [{"name": "Ann", "bot": False}, {"name": "Bo", "bot": True}, {"name": "Cy", "bot": True}]


class Web(unittest.TestCase):
    def setUp(self):
        self.server = create_server()
        self.port = self.server.server_address[1]
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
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

    def test_rejects_other_sites(self):
        body = {"players": PLAYERS}
        self.call("/api/new", body, 403, {"Origin": "http://evil.example"})
        self.call("/api/state", None, 403, {"Host": "evil.example"})
        self.call("/api/new", body, 200, {"Origin": f"http://127.0.0.1:{self.port}"})


if __name__ == "__main__":
    unittest.main()
