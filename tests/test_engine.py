"""Rulebook and FAQ (v1.5) tests. Player 0 is always dealt to first."""

import copy
import json
import pickle
import random
import unittest
from collections import Counter

from flip7 import (
    FLIP_THREE as F3,
    FREEZE as FZ,
    SECOND_CHANCE as SC,
    TIMES_TWO as X2,
    Assign,
    EventType,
    Game,
    Hand,
    Hit,
    IllegalAction,
    Status,
    Stay,
    number,
    plus,
    standard_deck,
)

FILLER = [number(12)] * 60


def cards(*items):
    return [number(i) if isinstance(i, int) else i for i in items]


def game(*items, players=3, filler=FILLER):
    names = [f"P{i}" for i in range(players)]
    return Game(names, dealer=players - 1, deck=cards(*items) + list(filler))


def play(g, *actions):
    for action in actions:
        g.apply(action)


def numbers(g, player):
    return [c.value for c in g.players[player].hand.numbers]


def targets(g):
    return [a.target for a in g.decision.options]


class Case(unittest.TestCase):
    def assertTurn(self, g, player):
        self.assertEqual(g.decision.player, player)
        self.assertIsNone(g.decision.card)

    def assertAssigning(self, g, player, card, to):
        self.assertEqual((g.decision.player, g.decision.card), (player, card))
        self.assertEqual(targets(g), to)


class DeckAndScoring(Case):
    def test_deck(self):
        count = Counter(standard_deck())
        self.assertEqual(sum(count.values()), 94)
        self.assertEqual(count[number(0)], 1)
        for n in range(1, 13):
            self.assertEqual(count[number(n)], n)
        for card in (F3, FZ, SC):
            self.assertEqual(count[card], 3)
        for card in (X2, *(plus(n) for n in (2, 4, 6, 8, 10))):
            self.assertEqual(count[card], 1)

    def test_scores(self):
        for nums, mods, expected in [
            ([11, 5, 12], [plus(4)], 32),  # rulebook p.5
            ([3, 11, 5, 7, 10], [], 36),  # p.10
            ([3, 11, 5, 7, 10], [X2], 72),
            ([3, 11, 5, 7, 10], [plus(10)], 46),
            ([3, 11, 5, 7, 10, 9, 4], [], 64),
            ([3, 11, 5, 7, 10, 9, 4], [X2], 113),  # bonus is not doubled
            ([7, 11], [plus(8), X2], 44),  # Case 10
            ([], [plus(2), plus(6), X2], 8),  # Case 11
            ([], [X2], 0),
        ]:
            with self.subTest(nums=nums, mods=mods):
                self.assertEqual(Hand(cards(*nums), mods).score(), expected)


class Turns(Case):
    def test_deal_then_turn_order(self):
        g = game(1, 2, 3, 4)
        self.assertEqual([numbers(g, i) for i in range(3)], [[1], [2], [3]])
        self.assertTurn(g, 0)
        g.apply(Hit())
        self.assertEqual(numbers(g, 0), [1, 4])
        self.assertTurn(g, 1)
        g.apply(Stay())
        self.assertTurn(g, 2)
        g.apply(Hit())
        self.assertTurn(g, 0)
        g.apply(Hit())
        self.assertTurn(g, 2)  # stayed player is skipped

    def test_round_end_scores_and_passes_deal(self):
        g = game(5, 6, 7, 5)
        play(g, Hit(), Stay(), Stay())
        r = g.results[0]
        self.assertEqual(r.scores, (0, 6, 7))
        self.assertEqual(r.statuses, (Status.BUSTED, Status.STAYED, Status.STAYED))
        self.assertEqual((g.round_number, g.dealer), (2, 0))
        self.assertTurn(g, 1)
        # Used cards are set aside, not shuffled back in.
        self.assertEqual(Counter(g.discard_pile), Counter(cards(5, 5, 6, 7)))

    def test_flip_7_ends_round_and_active_players_score(self):
        g = game(1, 12, 9, 2, 3, 4, 5, 6, 7)
        play(g, Hit(), Stay())
        play(g, Stay())
        play(g, *[Hit()] * 5)
        self.assertEqual(g.results[0].flip_7_player, 0)
        self.assertEqual(g.results[0].scores, (43, 12, 9))

    def test_flip_7_banks_players_still_active(self):
        g = game(F3, 1, 2, 3, 12, F3, 4, 5, 6, 11, 7, players=2)
        play(g, Assign(0), Hit(), Assign(0), Hit(), Hit())
        r = g.results[0]
        self.assertEqual(r.flip_7_player, 0)
        self.assertEqual(r.statuses, (Status.ACTIVE, Status.ACTIVE))
        self.assertEqual(r.scores, (28 + 15, 12 + 11))

    def test_cannot_stay_without_cards(self):
        g = game(FZ, 2, 3)
        g.apply(Assign(1))  # P0 dealt a Freeze and gave it away
        self.assertTurn(g, 0)
        self.assertEqual(g.decision.options, (Hit(),))
        with self.assertRaises(IllegalAction):
            g.apply(Stay())

    def test_illegal_action_leaves_state_unchanged(self):
        g = game(1, 2, 3)
        before = g.view()
        with self.assertRaises(IllegalAction):
            g.apply(Assign(0))
        self.assertEqual(g.view(), before)


class FreezeAndSecondChance(Case):
    def test_case_2_freeze_before_first_card(self):
        g = game(FZ, 2, 3)
        self.assertAssigning(g, 0, FZ, [0, 1, 2])
        g.apply(Assign(1))
        self.assertEqual(g.players[1].status, Status.FROZEN)
        self.assertEqual(numbers(g, 1), [])
        self.assertEqual(numbers(g, 2), [2])  # P1 skipped by the deal

    def test_case_3_4_freeze_self_keeps_card_and_banks(self):
        g = game(5, 6, 7, FZ)
        play(g, Hit(), Assign(0))
        self.assertEqual(g.players[0].hand.freeze, FZ)
        self.assertEqual(g.discard_pile, ())
        play(g, Stay(), Stay())
        self.assertEqual(g.results[0].scores, (5, 6, 7))

    def test_case_13_sole_player_freezes_self(self):
        g = game(5, 6, 7, FZ)
        play(g, Stay(), Stay(), Hit())
        self.assertEqual(g.results[0].statuses[2], Status.FROZEN)
        self.assertEqual(g.results[0].scores, (5, 6, 7))

    def test_case_5_6_second_chance_used(self):
        g = game(5, 6, 7, SC, 1, 2, 5)
        play(g, *[Hit()] * 4)
        self.assertEqual(numbers(g, 0), [5])
        self.assertIsNone(g.players[0].hand.second_chance)
        self.assertEqual(g.discard_pile, (SC, number(5)))
        self.assertTurn(g, 1)

    def test_case_7_unused_second_chance_discarded(self):
        g = game(SC, 6, 7)
        play(g, Stay(), Stay(), Stay())
        self.assertIsNone(g.players[0].hand.second_chance)
        self.assertIn(SC, g.discard_pile)

    def test_case_8_extra_second_chance_given_away(self):
        g = game(SC, 6, 7, SC, 1, 2, SC, 3)
        g.apply(Hit())
        self.assertAssigning(g, 0, SC, [1, 2])
        g.apply(Assign(1))
        self.assertEqual(g.players[1].hand.second_chance, SC)
        play(g, Hit(), Hit(), Hit())  # only P2 lacks one, so no choice
        self.assertEqual(g.players[2].hand.second_chance, SC)
        self.assertTurn(g, 1)

    def test_case_8_extra_second_chance_discarded(self):
        g = game(6, 7, SC, SC)
        play(g, Stay(), Stay(), Hit())
        self.assertEqual(g.discard_pile, (SC,))
        self.assertEqual(g.players[2].hand.second_chance, SC)


class FlipThree(Case):
    def test_case_12_17_initial_deal(self):
        g = game(F3, 1, 2, 3, 4, 5)
        self.assertAssigning(g, 0, F3, [0, 1, 2])
        g.apply(Assign(0))
        self.assertEqual([numbers(g, i) for i in range(3)], [[1, 2, 3], [4], [5]])
        self.assertEqual(g.discard_pile, (F3,))

    def test_case_18_initial_card_optional_after_flip_three(self):
        g = game(F3, 1, 2, 3, 4)
        g.apply(Assign(1))
        self.assertTurn(g, 1)  # asked during the deal; P2 has nothing yet
        self.assertEqual(numbers(g, 2), [])
        g.apply(Stay())
        self.assertEqual(numbers(g, 1), [1, 2, 3])
        self.assertEqual(numbers(g, 2), [4])
        self.assertTurn(g, 0)

    def test_case_19_turn_continues_from_player_dealt_the_card(self):
        g = game(1, 2, 3, 4, F3, F3, 5, 6, 7, 8, 9, players=4)
        play(g, Hit(), Assign(2))
        self.assertAssigning(g, 2, F3, [0, 1, 2, 3])
        g.apply(Assign(3))
        self.assertEqual(numbers(g, 3), [4, 7, 8, 9])
        self.assertTurn(g, 1)

    def test_case_14_15_20_bust_discards_set_aside_cards(self):
        g = game(1, 2, 3, F3, FZ, 2, 9)
        play(g, Hit(), Assign(1))
        self.assertEqual(g.players[1].status, Status.BUSTED)
        self.assertEqual(Counter(g.discard_pile), Counter([F3, FZ]))
        self.assertTurn(g, 2)
        g.apply(Hit())
        self.assertEqual(numbers(g, 2), [3, 9])  # no third card was drawn

    def test_case_21_flip_7_stops_flipping(self):
        g = game(F3, 1, 2, 3, 10, 11, F3, 4, 5, 6, F3, F3, 7, 8)
        play(g, Assign(0), Hit(), Assign(0))
        self.assertEqual(numbers(g, 0), [1, 2, 3, 4, 5, 6])
        play(g, Stay(), Stay(), Hit())
        # Alone: F3 on self, sets F3 aside, flips the 7, and stops.
        r = g.results[0]
        self.assertEqual(r.flip_7_player, 0)
        self.assertEqual(r.scores, (28 + 15, 10, 11))
        self.assertEqual(g.discard_pile.count(F3), 4)
        self.assertEqual(numbers(g, 1), [8])

    def test_case_22_24_second_chance_during_flip_three(self):
        for deck in (
            cards(SC, 2, 3, 4, 5, 6, F3, 4, 8, 9),  # Case 22: owned before
            cards(4, 2, 3, 1, 5, 6, F3, SC, 4, 9),  # Case 24: drawn during
        ):
            with self.subTest(deck=deck):
                g = game(*deck)
                play(g, *[Hit()] * 4, Assign(0))
                self.assertEqual(g.players[0].status, Status.ACTIVE)
                self.assertIsNone(g.players[0].hand.second_chance)
                self.assertIn(9, numbers(g, 0))
                self.assertEqual(numbers(g, 0).count(4), 1)

    def test_case_23_extra_second_chance_assigned_immediately(self):
        g = game(SC, 2, 3, F3, SC, 8, 9)
        play(g, Hit(), Assign(0))
        self.assertAssigning(g, 0, SC, [1, 2])
        self.assertEqual(numbers(g, 0), [])  # mid-flip
        g.apply(Assign(2))
        self.assertEqual(g.players[2].hand.second_chance, SC)
        self.assertEqual(numbers(g, 0), [8, 9])  # it counted as one of three

    def test_case_16_assign_all_before_any_effect(self):
        g = game(1, 2, 3, F3, FZ, F3, 4, 5, 6, 7)
        play(g, Hit(), Assign(0))
        self.assertAssigning(g, 0, FZ, [0, 1, 2])
        g.apply(Assign(1))
        self.assertEqual(g.players[1].status, Status.ACTIVE)
        self.assertAssigning(g, 0, F3, [0, 1, 2])  # P1 still a legal target
        g.apply(Assign(2))
        self.assertEqual(g.players[1].status, Status.FROZEN)
        self.assertEqual(numbers(g, 2), [3, 5, 6, 7])
        self.assertTurn(g, 2)

    def test_case_16a_freeze_then_flip_three_on_one_player(self):
        g = game(1, 2, 3, F3, FZ, F3, 4)
        play(g, Hit(), Assign(0), Assign(1), Assign(1))
        self.assertEqual(g.players[1].status, Status.FROZEN)
        self.assertEqual(numbers(g, 1), [2])
        self.assertEqual(g.discard_pile, (F3, F3))

    def test_case_16b_two_flip_threes_on_one_player(self):
        g = game(1, 2, 3, F3, F3, F3, 4, 5, 6, 7, 8, 9, plus(2))
        play(g, Hit(), Assign(0), Assign(1), Assign(1))
        self.assertEqual(numbers(g, 1), [2, 5, 6, 7, 8, 9])
        self.assertEqual(g.players[1].hand.modifiers, [plus(2)])
        self.assertTurn(g, 1)

    def test_case_16b_bust_on_first_discards_second(self):
        g = game(1, 2, 3, F3, F3, F3, 4, 2, 9)
        play(g, Hit(), Assign(0), Assign(1), Assign(1))
        self.assertEqual(g.players[1].status, Status.BUSTED)
        self.assertEqual(g.discard_pile.count(F3), 3)
        self.assertTurn(g, 2)

    def test_case_16c_assign_to_player_with_pending_freeze(self):
        g = game(1, 2, 3, F3, F3, FZ, 4, F3, 5, 6)
        play(g, Hit(), Assign(0), Assign(1), Assign(2))
        self.assertAssigning(g, 1, F3, [0, 1, 2])
        g.apply(Assign(2))
        self.assertEqual(g.players[2].status, Status.FROZEN)
        self.assertEqual(numbers(g, 2), [3])
        self.assertEqual(g.discard_pile, (F3, F3, F3))
        self.assertTurn(g, 1)


class DeckAndGameEnd(Case):
    def test_reshuffle_leaves_cards_on_table(self):
        g = game(5, 6, 7, 5, filler=cards(8, 9))
        play(g, Hit(), Stay(), Stay())  # P0 busts; round 2 deals 8, 9, reshuffle
        self.assertIn(EventType.RESHUFFLED, [e.type for e in g.events])
        held = [c for p in g.players for c in p.hand.cards()]
        self.assertIn(number(8), held)
        self.assertEqual(g.draw_pile_size + len(held), 6)
        self.assertEqual(g.discard_pile, ())

    def test_out_of_cards_ends_round(self):
        g = game(5, 6, 7, filler=())
        g.apply(Hit())
        self.assertEqual(g.results[0].scores, (5, 6, 7))

    def test_endless_flip_three_loop_ends_round(self):
        # Only Flip Threes and a Second Chance nobody can take still circulate.
        g = game(5, 6, SC, F3, F3, F3, SC, filler=())
        play(g, Stay(), Stay(), Hit())
        self.assertIn(EventType.OUT_OF_CARDS, [e.type for e in g.events])
        self.assertEqual(g.results[0].scores, (5, 6, 0))

    def near_end(self, totals):
        g = game(5, 6, 7, 8, 9, 10)
        for player, total in zip(g.players, totals):
            player.total = total
        play(g, Stay(), Stay(), Stay())
        return g

    def test_highest_total_wins(self):
        g = self.near_end([195, 196, 0])
        self.assertTrue(g.is_over)
        self.assertEqual(g.winner, 1)
        self.assertIsNone(g.decision)
        with self.assertRaises(IllegalAction):
            g.apply(Hit())

    def test_199_is_not_enough(self):
        self.assertFalse(self.near_end([194, 0, 0]).is_over)

    def test_case_9_tie_means_everyone_plays_on(self):
        g = self.near_end([196, 195, 192])
        self.assertFalse(g.is_over)
        self.assertEqual(g.active_players(), [0, 1, 2])
        play(g, Stay(), Stay(), Stay())  # P1 8, P2 9, P0 10
        self.assertEqual(g.winner, 0)

    def test_second_deck_above_18_players(self):
        for players, size in ((18, 94), (19, 188)):
            g = Game([str(i) for i in range(players)], seed=1)
            self.assertEqual(total_cards(g), size)


def total_cards(g):
    held = sum(len(p.hand.cards()) for p in g.players)
    pending = len(g._to_assign) + len(g._effects)
    if g._flip_three:
        pending += 1 + len(g._flip_three.set_aside)
    return g.draw_pile_size + len(g.discard_pile) + held + pending


class FullGames(Case):
    def test_random_games_keep_invariants(self):
        for seed in range(600):
            rng = random.Random(seed)
            count = rng.choice([1, 2, 3, 4, 6, 10, 18, 20])
            hit_rate = rng.choice([0.5, 0.8, 0.97])
            g = Game([str(i) for i in range(count)], seed=seed)
            size = total_cards(g)
            while not g.is_over:
                self.assertEqual(total_cards(g), size)
                self.assertIs(g.players[g.decision.player].status, Status.ACTIVE)
                for p in g.players:
                    values = [c.value for c in p.hand.numbers]
                    self.assertEqual(len(values), len(set(values)))
                    self.assertLess(len(values), 7)
                if g.decision.card is None:
                    stay = Stay() in g.decision.options and rng.random() > hit_rate
                    g.apply(Stay() if stay else Hit())
                else:
                    g.apply(rng.choice(g.decision.options))
            totals = [p.total for p in g.players]
            self.assertGreaterEqual(totals[g.winner], 200)
            self.assertEqual(totals.count(max(totals)), 1)
            self.assertEqual(totals[g.winner], max(totals))
            self.assertEqual(totals, [sum(s) for s in zip(*(r.scores for r in g.results))])

    def test_seed_copy_and_pickle_are_deterministic(self):
        def finish(g):
            rng = random.Random(7)
            while not g.is_over:
                g.apply(rng.choice(g.decision.options))
            return g.events

        a = Game(["a", "b", "c"], seed=42)
        others = [Game(["a", "b", "c"], seed=42), copy.deepcopy(a),
                  pickle.loads(pickle.dumps(a))]
        json.dumps(a.view())
        expected = finish(a)
        for other in others:
            self.assertEqual(finish(other), expected)


if __name__ == "__main__":
    unittest.main()
