# Flip 7 engine

A rules engine for Flip 7 (ruleset 3.1 and FAQ v1.5). Python 3.10+, no dependencies.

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
