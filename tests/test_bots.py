import unittest

from flip7 import FLIP_THREE, FREEZE, SECOND_CHANCE, Assign, Game, Hit, Stay, number
from flip7.bots import bust_chance, choose_action


def game(*items):
    deck = [number(i) if isinstance(i, int) else i for i in items]
    return Game(["a", "b", "c"], dealer=2, deck=deck)


class Bots(unittest.TestCase):
    def test_hits_when_safe_and_stays_when_risky(self):
        self.assertEqual(choose_action(game(5, 6, 7, 1, 2, 3)), Hit())
        self.assertEqual(choose_action(game(5, 6, 7, 5, 5, 1)), Stay())

    def test_bust_chance(self):
        self.assertEqual(bust_chance(game(5, 6, 7, 5, 5, 1, 2), 0), 0.5)
        self.assertEqual(bust_chance(game(SECOND_CHANCE, 6, 7, 5), 0), 0)

    def test_freezes_the_leader(self):
        g = game(5, 6, 7, FREEZE, 1)
        g.apply(Hit())
        self.assertEqual(choose_action(g), Assign(2))

    def test_takes_an_early_flip_three(self):
        self.assertEqual(choose_action(game(FLIP_THREE, 1, 2, 3, 4)), Assign(0))

    def test_plays_full_legal_games(self):
        for seed in range(150):
            g = Game([str(i) for i in range(seed % 18 + 1)], seed=seed)
            while not g.is_over:
                g.apply(choose_action(g))  # raises if illegal
            self.assertLess(g.round_number, 60)


if __name__ == "__main__":
    unittest.main()
