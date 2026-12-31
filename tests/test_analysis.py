import copy
import unittest

from flip7 import FREEZE, SECOND_CHANCE, Assign, Game, Hit, Reveal, Stay, number
from flip7.analysis import analyze
from flip7.winning import win_chance


def position(hand, totals, *, others=(11, 10, 9)):
    """Player 0 to choose with `hand`; the other players have already stayed."""
    game = Game([str(i) for i in range(len(totals))], dealer=len(totals) - 1, manual=True)
    for player, total in zip(game.players, totals):
        player.total = total
    for card in (hand[0], *others[: len(totals) - 1]):
        game.apply(Reveal(number(card)))
    for card in hand[1:]:
        game.apply(Hit())
        game.apply(Reveal(number(card)))
        while game.decision.player != 0:
            game.apply(Stay())
    return game


def best(game):
    return analyze(game).best.action


class WinChance(unittest.TestCase):
    def test_adds_up_and_is_fair(self):
        for totals in ([0, 0, 0], [50, 120, 180, 10], [199, 199], [0] * 18):
            chances = [win_chance(totals, i) for i in range(len(totals))]
            self.assertAlmostEqual(sum(chances), 1, places=2)
        self.assertAlmostEqual(win_chance([70, 70, 70], 1), 1 / 3, places=3)

    def test_rises_with_your_score_and_falls_with_theirs(self):
        mine = [win_chance([t, 100, 100], 0) for t in range(0, 200, 10)]
        theirs = [win_chance([100, t, 100], 0) for t in range(0, 200, 10)]
        self.assertEqual(mine, sorted(mine))
        self.assertEqual(theirs, sorted(theirs, reverse=True))

    def test_finished_games(self):
        self.assertEqual(win_chance([205, 201, 0], 0), 1)
        self.assertEqual(win_chance([205, 201, 0], 1), 0)
        self.assertEqual(win_chance([205, 205, 0], 0), 0.5)


class Analyze(unittest.TestCase):
    def test_same_hand_is_played_bolder_when_behind(self):
        hand = (10, 8, 7)
        ahead = analyze(position(hand, [185, 100, 100]))
        behind = analyze(position(hand, [170, 189, 100]))  # they reach 200 now
        self.assertEqual(ahead.best.action, Stay())
        self.assertEqual(behind.best.action, Hit())
        self.assertEqual(behind.points_only, Stay())  # points alone say otherwise

    def test_stays_once_the_game_is_won(self):
        analysis = analyze(position((12, 10, 9), [170, 189, 100]))
        self.assertEqual(analysis.best.action, Stay())
        self.assertEqual(analysis.best.win_chance, 1)

    def test_long_shots_are_still_worth_taking(self):
        analysis = analyze(position((12, 10, 9), [120, 195]))
        self.assertEqual(analysis.best.action, Hit())
        self.assertGreater(analysis.best.win_chance, 0.005)

    def test_hits_when_it_cannot_hurt(self):
        self.assertEqual(best(position((2, 3), [50, 50, 50])), Hit())

    def test_freezes_the_threat(self):
        game = Game(["a", "b", "c"], dealer=2, manual=True)
        for player, total in zip(game.players, (120, 185, 20)):
            player.total = total
        for card in (number(5), number(4), number(12)):
            game.apply(Reveal(card))
        game.apply(Hit())
        game.apply(Reveal(FREEZE))
        self.assertEqual(best(game), Assign(1))

    def test_does_not_help_the_leader_with_a_second_chance(self):
        game = Game(["a", "b", "c"], dealer=2, manual=True)
        for player, total in zip(game.players, (150, 180, 10)):
            player.total = total
        for card in (SECOND_CHANCE, number(9), number(12)):
            game.apply(Reveal(card))
        game.apply(Hit())
        game.apply(Reveal(SECOND_CHANCE))
        self.assertEqual(best(game), Assign(2))

    def test_ignores_the_real_deck_order_and_leaves_the_game_alone(self):
        game = Game(["a", "b", "c"], seed=5)
        while game.decision.kind != "hit_or_stay":
            game.apply(game.decision.options[0])
        other = copy.deepcopy(game)
        before = game.view()
        first = analyze(game, playouts=600)
        self.assertEqual(first, analyze(other, playouts=600))  # repeatable
        self.assertEqual(game.view(), before)
        self.assertEqual(game._draw_pile, other._draw_pile)

    def test_rejects_positions_without_a_choice(self):
        with self.assertRaises(ValueError):
            analyze(Game(["a", "b"], manual=True))
        with self.assertRaises(ValueError):
            analyze(Game(["a"], seed=1))


if __name__ == "__main__":
    unittest.main()
