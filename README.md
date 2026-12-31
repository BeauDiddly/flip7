# Flip 7 engine

A rules engine for Flip 7 (ruleset 3.1 and FAQ v1.5), playable in your browser. Python 3.10+, no dependencies.

## Play

From this folder, run:

```bash
python3 -m flip7
```

Your browser opens with a table for 1 to 18 players, each a person or the
computer. People share the screen. Press H to hit and S to stay.

The page is only available on your computer. Use `--port` to change the port and
`--no-browser` to open the page yourself.

## Record a real game

Choose **Record a real game**, list the players in turn order, and say who deals
first. Then tap each card as it is dealt; tapping a card on someone's turn records
a hit. **Undo** takes back one step at a time.

- **What's the best move?** gives advice for the current choice.
- **Review game** checks every choice so far and shows what each mistake cost.
- Start with a full, shuffled deck, and only reshuffle when it runs out. If you
  reshuffle sooner, press **We reshuffled early** so the card counts stay right.

Recorded games are saved after every step in `~/.flip7/games` (change this with
`--games-dir`) and can be reopened later. Games played on the page can be reviewed
too, but are lost when you stop the program.

## How the advice works

The best move is the one with the highest chance of winning the *game*, not the
most points this round. The analyzer:

1. plays each option out to the end of the round up to thousands of times, with
   the unseen cards in random order;
2. turns the resulting totals into a chance of winning, using a model of the race
   to 200 (`flip7/winning.py`);
3. keeps going until one option is clearly better or they are practically tied.

So the same hand can call for a hit when you are behind and a stay when you are
ahead. Everyone is assumed to play to win from then on; it does not learn how your
friends really play. The results are estimates, and options too close to separate
are shown as such.

## Use the engine

The engine plays forward until someone has a choice, exposes it as
`game.decision`, and continues when you pass one of its options to `apply()`.

```python
from flip7 import Assign, Game, Hit, Stay

game = Game(["Ann", "Bo", "Cy"], seed=1)

while not game.is_over:
    decision = game.decision
    hand = game.players[decision.player].hand
    if decision.card:                       # assign a Freeze, Flip Three or Second Chance
        action = decision.options[0]
    elif Stay() in decision.options and hand.score() >= 25:
        action = Stay()
    else:
        action = Hit()
    events = game.apply(action)             # what just happened, for logs or a UI

print(game.players[game.winner].name, [p.total for p in game.players])
```

- `game.view()`: the public table state as JSON-ready data, without the draw order
- `game.results`: scores and final hands for each finished round
- `game.events`: the full event log
- `game.unseen_cards()`: which cards are left in the draw pile, for card counting
- `flip7.bots.choose_action(game)`: the computer player's choice
- `flip7.analysis.analyze(game)`: every option's chance of winning, best first
- `Game(..., manual=True)`: a game with real cards, which asks for each one with a
  `Reveal` decision
- `flip7.recording.Recording`: undo, save, load and replay to any point
- `Game(..., deck=[...])`: an exact draw order, for tests or replays
- Games can be copied with `copy.deepcopy` and saved with `pickle`

Run the tests with `python3 -m unittest`.

## Where the rules are silent

- **Nothing useful left to draw** (possible with many players): the round ends
  and everyone who hasn't busted scores their hand.
- **Two x2 cards** in a two-deck game: number cards are doubled once.
- **A Second Chance received before your initial card**: you still get that card.
  Only a Flip Three makes it optional (FAQ case 18).
- **Forced assignments** (only one legal target) happen without a decision.
- **Fewer than 3 players** is allowed, for the rulebook's solo challenge.

## License

[MIT](LICENSE). This covers the code only. This is an unofficial project, not
affiliated with the publisher of Flip 7.
