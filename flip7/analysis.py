"""Find the move that gives the best chance of winning the game.

Each option is played out many times to the end of the round, with the unseen
cards in a random order, and the resulting totals are turned into a chance of
winning. Points only matter through that chance, so the advice gets bolder when a
player is behind and safer when they are ahead.

Everyone in those playouts plays to win too: they hit when an optimal-stopping
calculation on their own hand says it raises their chance of winning.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from math import sqrt

from .bots import bust_chance, choose_action
from .cards import FLIP_7_BONUS, FLIP_7_COUNT, TIMES_TWO, Hand, Kind, standard_deck
from .engine import Action, Assign, Decision, Game, Hit, Player, Status, Stay
from .engine import _FlipThree
from .winning import ROUND_SCORES, win_chance

DEFAULT_PLAYOUTS = 6000
_BATCH = 100
_PILOT = 60
_CLEAR = 3.0  # standard errors that make one option clearly better
_TIED = 0.02  # a gap too small to measure further, as a share of the odds
_MIN_TRIALS = 400  # don't judge an option on fewer: long shots rarely come in


@dataclass(frozen=True)
class Option:
    action: Action
    win_chance: float
    margin: float  # standard error of the gap to the best option; 0 for the best
    round_score: float  # the player's average score for this round


@dataclass(frozen=True)
class Analysis:
    player: int
    options: tuple[Option, ...]  # best first
    points_only: Action  # what a player who ignores the total scores would do
    bust_chance: float  # for the player's next card
    win_chances: tuple[float, ...]  # every player's, if the best move is made

    @property
    def best(self) -> Option:
        return self.options[0]

    @property
    def is_close(self) -> bool:
        """Whether the best two options are too close to separate."""
        if len(self.options) < 2:
            return False
        second = self.options[1]
        return self.best.win_chance - second.win_chance < 2 * second.margin


def analyze(game: Game, *, playouts: int = DEFAULT_PLAYOUTS, seed: int = 0) -> Analysis:
    """Rank the options for the player who must decide now.

    playouts: the most rounds to play out, shared between the options. Clearly
              worse options are dropped early.
    """
    decision = game.decision
    if decision is None or decision.kind == "reveal":
        raise ValueError("no player has a choice to make")
    if len(game.players) < 2:
        raise ValueError("analysis needs at least two players")

    rng = random.Random(seed)
    player = decision.player
    policy = _Policy(game, _guess_outcomes(game, rng), look_ahead=False)
    pilot = [_play_out(game, None, policy, rng) for _ in range(_PILOT)]
    policy = _Policy(game, pilot)

    trials = [_Trial(action) for action in decision.options]
    running = list(trials)
    min_trials = min(_MIN_TRIALS, playouts // (2 * len(trials)))
    done = 0
    while done < playouts and (len(running) > 1 or done == 0):
        for _ in range(_BATCH):
            # Every option faces the same card order, so luck mostly cancels out.
            order_seed = rng.getrandbits(64)
            for trial in running:
                order = random.Random(order_seed)
                trial.add(_play_out(game, trial.action, policy, order), player, game)
        done += _BATCH * len(running)
        leader = max(running, key=_Trial.mean)
        if len(leader.wins) < min_trials:
            continue
        running = [
            t
            for t in running
            if t is leader or leader.mean() - t.mean() <= _CLEAR * t.margin(leader)
        ]
        tied = _TIED * min(leader.mean(), 1 - leader.mean())
        if all(
            leader.mean() - t.mean() + 2 * t.margin(leader) < tied
            for t in running
            if t is not leader
        ):
            break

    leader = max(running, key=_Trial.mean)
    # A dropped option may have a lucky average from fewer playouts, so options
    # that lasted longer rank first.
    trials.sort(key=lambda t: (t is leader, len(t.wins), t.mean()), reverse=True)
    sample = leader.totals[:200]
    return Analysis(
        player=player,
        options=tuple(
            Option(
                action=t.action,
                win_chance=min(t.mean(), leader.mean()),
                margin=0.0 if t is leader else t.margin(leader),
                round_score=t.points / len(t.wins),
            )
            for t in trials
        ),
        points_only=choose_action(game),
        bust_chance=bust_chance(game, player),
        win_chances=tuple(
            sum(win_chance(totals, i) for totals in sample) / len(sample)
            for i in range(len(game.players))
        ),
    )


@dataclass
class _Trial:
    """Playouts of one option."""

    action: Action
    wins: list[float] = field(default_factory=list)
    totals: list[list[int]] = field(default_factory=list)
    points: int = 0

    def add(self, totals: list[int], player: int, game: Game) -> None:
        self.wins.append(win_chance(totals, player))
        self.totals.append(totals)
        self.points += totals[player] - game.players[player].total

    def mean(self) -> float:
        return sum(self.wins) / len(self.wins)

    def margin(self, other: _Trial) -> float:
        """The standard error of the average gap between two options."""
        gaps = [a - b for a, b in zip(self.wins, other.wins)]
        mean = sum(gaps) / len(gaps)
        variance = sum((gap - mean) ** 2 for gap in gaps) / (len(gaps) - 1)
        return sqrt(variance / len(gaps))


# --- Playouts ----------------------------------------------------------------


class _Playout(Game):
    """A copy of a game that stops at the end of the round and keeps no log."""

    def __init__(self, game: Game, rng: random.Random):
        self.players = [
            Player(
                p.name,
                p.total,
                Hand(
                    p.hand.numbers.copy(),
                    p.hand.modifiers.copy(),
                    p.hand.second_chance,
                    p.hand.freeze,
                    p.hand.bust_card,
                ),
                p.status,
                p.resolved_flip_three,
            )
            for p in game.players
        ]
        self.dealer = game.dealer
        self.manual = False
        self.round_number = game.round_number
        self.decision = game.decision
        self.winner = None
        self.events = []
        self.final_totals: list[int] | None = None

        self._rng = rng
        self._draw_pile = game._draw_pile.copy()
        rng.shuffle(self._draw_pile)  # nobody knows the order
        self._discard = game._discard.copy()
        self._round_over = game._round_over
        self._flip_7_player = game._flip_7_player
        self._to_deal = game._to_deal.copy()
        self._turn = game._turn
        self._to_assign = game._to_assign.copy()
        self._assigner = game._assigner
        self._effects = game._effects.copy()
        flip = game._flip_three
        self._flip_three = flip and _FlipThree(
            flip.player, flip.card, flip.remaining, flip.set_aside.copy()
        )

    @property
    def is_over(self) -> bool:
        return self.final_totals is not None

    def _end_round(self) -> None:
        self.final_totals = [p.total + p.hand.score() for p in self.players]

    def _emit(self, *args, **kwargs) -> None:
        pass


def _play_out(
    game: Game, action: Action | None, policy: _Policy, rng: random.Random
) -> list[int]:
    """Everyone's total at the end of the round, after `action` and policy play."""
    playout = _Playout(game, rng)
    if action is not None:
        playout.apply(action)
    while playout.final_totals is None:
        playout.apply(policy.choose(playout))
    return playout.final_totals


def _guess_outcomes(game: Game, rng: random.Random) -> list[list[int]]:
    """Rough end-of-round totals, before there are any playouts to learn from."""
    scores = range(len(ROUND_SCORES))
    return [
        [
            p.total
            + (
                rng.choices(scores, ROUND_SCORES)[0]
                if p.status is Status.ACTIVE
                else p.hand.score()
            )
            for p in game.players
        ]
        for _ in range(_PILOT)
    ]


# --- How players behave in playouts ------------------------------------------


class _Policy:
    """Fast play-to-win decisions for every player during one round.

    `outcomes` are plausible end-of-round totals. A player judges a score by
    their average chance of winning with it against those.

    With `look_ahead`, players plan several cards ahead. That is worked out in
    full only for the + modifiers and Second Chance they hold now. If they pick
    up others during a playout, they look one card ahead, which is much faster.
    """

    def __init__(
        self, game: Game, outcomes: list[list[int]], *, look_ahead: bool = True
    ):
        self._look_ahead = look_ahead
        self._extras = [_extras(p.hand)[::2] for p in game.players]
        self._start = [p.total for p in game.players]
        self._outcomes = outcomes[: max(6, 160 // len(game.players))]
        self._held = [
            sum(1 << c.value for c in p.hand.numbers) for p in game.players
        ]

        unseen = game.unseen_cards()
        if unseen.total() < 15:  # about to reshuffle
            unseen.update(game.discard_pile)
        if not unseen:
            unseen.update(standard_deck())
        self._numbers = [0] * 13
        self._plus: list[tuple[int, int]] = []
        self._times_two = 0
        for card, count in unseen.items():
            if card.kind is Kind.NUMBER:
                self._numbers[card.value] = count
            elif card.kind is Kind.PLUS:
                self._plus.append((card.value, count))
            elif card.kind is Kind.TIMES_TWO:
                self._times_two = count

        self._worths: dict[tuple[int, int], float] = {}
        self._hits: dict[tuple, float | None] = {}

    def choose(self, game: Game) -> Action:
        decision = game.decision
        if decision.card is not None:
            return self._assign(game, decision)
        if len(decision.options) == 1:
            return decision.options[0]
        player = decision.player
        hand = game.players[player].hand
        mask = 0
        for card in hand.numbers:
            mask |= 1 << card.value
        hit = self._hit(player, mask, *_extras(hand))
        if hit is None:
            return Stay()
        stay = self._worth(player, hand.score())
        # With no chance of winning by staying, there is nothing to lose.
        return Hit() if hit > stay or stay == 0 else Stay()

    def _worth(self, player: int, score: int) -> float:
        """The chance of winning if the player ends the round with this score."""
        key = (player, score)
        worth = self._worths.get(key)
        if worth is None:
            total = self._start[player] + score
            worth = 0.0
            for outcome in self._outcomes:
                totals = outcome.copy()
                totals[player] = total
                worth += win_chance(totals, player)
            worth /= len(self._outcomes)
            self._worths[key] = worth
        return worth

    def _hit(
        self, player: int, mask: int, plus: int, double: bool, safe: bool
    ) -> float | None:
        """The value of hitting and then playing on well. None if no number card
        can be drawn.

        Only the player's own hand changes in this calculation. Action cards
        count as drawing again, and modifiers as a bonus on top.
        """
        key = (player, mask, plus, double, safe)
        if key in self._hits:
            return self._hits[key]

        numbers = [n for n in range(13) if mask >> n & 1]
        base = sum(numbers)
        multiplier = 2 if double else 1
        score = base * multiplier + plus
        plus_now, safe_now = self._extras[player]
        look_ahead = (
            self._look_ahead
            and plus == plus_now
            and (safe_now or not safe)
        )
        drawn = mask & ~self._held[player]  # already taken from the deck
        value = 0.0
        ways = 0
        for n, count in enumerate(self._numbers):
            if mask >> n & 1:
                count -= drawn >> n & 1
                if count > 0:
                    ways += count
                    if not safe:
                        value += count * self._worth(player, 0)
                    elif look_ahead:
                        value += count * self._best(
                            player, mask, plus, double, False, score
                        )
                    else:
                        value += count * self._worth(player, score)
            elif count:
                ways += count
                after = score + n * multiplier
                if len(numbers) + 1 == FLIP_7_COUNT:
                    value += count * self._worth(player, after + FLIP_7_BONUS)
                elif look_ahead:
                    value += count * self._best(
                        player, mask | 1 << n, plus, double, safe, after
                    )
                else:
                    value += count * self._worth(player, after)
        if not ways:
            self._hits[key] = None
            return None

        now = self._worth(player, score)
        for bonus, count in self._plus:
            value += count * (self._worth(player, score + bonus) - now)
        if self._times_two and not double:
            value += self._times_two * (self._worth(player, score + base) - now)
        self._hits[key] = value = value / ways
        return value

    def _best(
        self, player: int, mask: int, plus: int, double: bool, safe: bool, score: int
    ) -> float:
        stay = self._worth(player, score)
        hit = self._hit(player, mask, plus, double, safe)
        return stay if hit is None else max(stay, hit)

    def _assign(self, game: Game, decision: Decision) -> Assign:
        """Rules of thumb; the option being analyzed itself is always tried."""
        me, players = decision.player, game.players
        options = decision.options

        def standing(option: Assign) -> int:
            p = players[option.target]
            return p.total + p.hand.score()

        if decision.card.kind is Kind.SECOND_CHANCE:
            return min(options, key=standing)
        if decision.card.kind is Kind.FLIP_THREE and len(players[me].hand.numbers) <= 2:
            return Assign(me)
        opponents = [o for o in options if o.target != me]
        if decision.card.kind is Kind.FREEZE:
            return max(opponents, key=standing)

        def danger(option: Assign) -> tuple[int, int]:
            hand = players[option.target].hand
            numbers = 0 if hand.second_chance else len(hand.numbers)
            return numbers, standing(option)

        return max(opponents, key=danger)


def _extras(hand: Hand) -> tuple[int, bool, bool]:
    """The total of the + modifiers, and whether there is an x2 and a Second Chance."""
    return (
        sum(card.value for card in hand.modifiers),
        TIMES_TWO in hand.modifiers,
        hand.second_chance is not None,
    )
