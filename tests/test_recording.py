import json
import random
import unittest

from flip7 import (
    FLIP_THREE,
    FREEZE,
    Assign,
    EventType,
    Game,
    Hit,
    IllegalAction,
    Reshuffle,
    Reveal,
    Stay,
    number,
)
from flip7.recording import Recording


def play_randomly(recording, rng, steps=None):
    """Play with a random choice each time; weight cards by how many are left."""
    while not recording.game.is_over and steps != 0:
        options = recording.game.decision.options
        if recording.game.decision.kind == "reveal":
            left = recording.game.drawable_cards()
            options = [Reveal(card) for card in left.elements()]
        recording.apply(rng.choice(options))
        steps = steps and steps - 1


class ManualGames(unittest.TestCase):
    def test_matches_an_automatic_game_with_the_same_cards(self):
        for seed in range(60):
            rng = random.Random(seed)
            names = [str(i) for i in range(rng.randint(1, 18))]
            manual = Recording(names)
            automatic = Game(names, seed=seed)
            drawn = iter(())
            position = 0
            while not automatic.is_over:
                # Feed the manual game every card the automatic one has drawn.
                events = automatic.events[position:]
                position = len(automatic.events)
                drawn = iter(
                    e.card for e in events if e.type is EventType.CARD_DRAWN
                )
                for card in drawn:
                    manual.apply(Reveal(card))
                self.assertEqual(manual.game.view(), automatic.view())
                choice = rng.choice(automatic.decision.options)
                manual.apply(choice)
                automatic.apply(choice)
            for event in automatic.events[position:]:
                if event.type is EventType.CARD_DRAWN:
                    manual.apply(Reveal(event.card))
            self.assertEqual(manual.game.results, automatic.results)

    def test_only_offers_cards_that_are_left(self):
        recording = Recording(["a", "b"])
        recording.draw(number(0))
        self.assertNotIn(Reveal(number(0)), recording.game.decision.options)
        with self.assertRaises(IllegalAction):
            recording.draw(number(0))
        self.assertEqual(recording.actions, [Reveal(number(0))])

    def test_early_reshuffle_returns_discards(self):
        recording = Recording(["a", "b"])
        for card in (number(5), number(1)):
            recording.draw(card)
        recording.apply(Stay())
        recording.apply(Stay())  # round 2; the 1 is discarded
        self.assertNotIn(number(1), recording.game.drawable_cards())
        recording.apply(Reshuffle())
        self.assertIn(Reveal(number(1)), recording.game.decision.options)
        self.assertEqual(recording.game.discard_pile, ())
        with self.assertRaises(IllegalAction):
            Game(["a", "b"], seed=1).apply(Reshuffle())


class Recordings(unittest.TestCase):
    def test_undo_takes_back_a_hit_with_its_card(self):
        recording = Recording(["a", "b"], dealer=1)
        for card in (number(5), number(6)):
            recording.draw(card)
        before = recording.game.view()
        recording.draw(FREEZE)
        recording.undo()
        self.assertEqual(recording.game.view(), before)
        recording.undo()
        self.assertEqual(recording.actions, [Reveal(number(5))])
        recording.undo()
        with self.assertRaises(IllegalAction):
            recording.undo()

    def test_undo_takes_back_one_card_of_a_flip_three(self):
        recording = Recording(["a", "b"], dealer=1)
        recording.draw(FLIP_THREE)
        recording.apply(Assign(0))
        recording.draw(number(5))
        before = recording.game.view()
        recording.draw(number(6))
        recording.undo()
        self.assertEqual(recording.game.view(), before)

    def test_undoing_everything_replays_each_earlier_state(self):
        recording = Recording(["a", "b", "c"])
        play_randomly(recording, random.Random(4), steps=80)
        while recording.actions:
            recording.undo()
            expected = recording.game_at(len(recording.actions)).view()
            self.assertEqual(recording.game.view(), expected)

    def test_saving_and_loading(self):
        for seed in (None, 7):
            recording = Recording(["a", "b", "c"], dealer=1, seed=seed)
            play_randomly(recording, random.Random(1))
            data = json.loads(json.dumps(recording.to_dict()))
            loaded = Recording.from_dict(data)
            self.assertEqual(loaded.game.view(), recording.game.view())
            self.assertEqual(loaded.game.events, recording.game.events)

    def test_rejects_invalid_data(self):
        good = Recording(["a", "b"]).to_dict()
        for bad in (
            {},
            [],
            {**good, "format": 99},
            {**good, "actions": [{"action": "stay"}]},
            {**good, "actions": [{"action": "card", "card": "99"}]},
            {**good, "dealer": 5},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Recording.from_dict(bad)

    def test_positions_are_the_real_choices(self):
        recording = Recording(["a", "b"], dealer=1)
        for card in (FREEZE,):
            recording.draw(card)
        recording.apply(Assign(1))
        recording.draw(number(5))  # forced: no cards yet
        recording.draw(number(6))
        recording.apply(Stay())
        positions = recording.positions()
        self.assertEqual([p.chosen for p in positions], [Assign(1), Hit(), Stay()])
        self.assertEqual([p.card for p in positions], [FREEZE, None, None])
        for p in positions:
            self.assertEqual(recording.game_at(p.index).view(), p.view)


if __name__ == "__main__":
    unittest.main()
