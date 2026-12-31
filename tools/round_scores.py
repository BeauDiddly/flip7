"""Regenerate ROUND_SCORES in flip7/winning.py: python3 -m tools.round_scores

It counts what the points-only computer player scores per round, over
four-player games.
"""

from collections import Counter

from flip7 import Game
from flip7.bots import choose_action

GAMES = 4000


def main() -> None:
    counts: Counter[int] = Counter()
    for seed in range(GAMES):
        game = Game(["a", "b", "c", "d"], seed=seed)
        while not game.is_over:
            game.apply(choose_action(game))
        for result in game.results:
            counts.update(result.scores)
    row = [counts[score] for score in range(max(counts) + 1)]
    print("ROUND_SCORES = (")
    for i in range(0, len(row), 12):
        print("    " + " ".join(f"{n}," for n in row[i : i + 12]))
    print(")")


if __name__ == "__main__":
    main()
