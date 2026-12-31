"""A computer player that counts cards, using only public information."""

from __future__ import annotations

from .cards import FLIP_7_BONUS, FLIP_7_COUNT, TIMES_TWO, Kind
from .engine import Action, Assign, Game, Hit, Stay


def choose_action(game: Game) -> Action:
    """Pick an action for whichever player must decide now."""
    decision = game.decision
    if decision is None:
        raise ValueError("the game is over")
    if decision.card is not None:
        return Assign(_choose_target(game))
    if Stay() not in decision.options:
        return Hit()
    current = game.players[decision.player].hand.score()
    return Hit() if _expected_score_after_hit(game, decision.player) > current else Stay()


def bust_chance(game: Game, player: int) -> float:
    """The chance that the player's next card busts them."""
    hand = game.players[player].hand
    unseen = game.unseen_cards()
    if hand.second_chance is not None or not unseen:
        return 0.0
    duplicates = sum(
        count
        for card, count in unseen.items()
        if card.kind is Kind.NUMBER and hand.has_number(card.value)
    )
    return duplicates / unseen.total()


def _expected_score_after_hit(game: Game, player: int) -> float:
    """The average hand score after one more card, ignoring what follows it."""
    hand = game.players[player].hand
    unseen = game.unseen_cards()
    if not unseen:
        return hand.score()  # about to reshuffle; don't gamble on it
    current = hand.score()
    multiplier = 2 if TIMES_TWO in hand.modifiers else 1
    total = 0.0
    for card, count in unseen.items():
        after = current
        if card.kind is Kind.PLUS:
            after += card.value
        elif card.kind is Kind.TIMES_TWO and multiplier == 1:
            after += sum(c.value for c in hand.numbers)
        elif card.kind is Kind.NUMBER:
            if not hand.has_number(card.value):
                after += card.value * multiplier
                if len(hand.numbers) + 1 == FLIP_7_COUNT:
                    after += FLIP_7_BONUS
            elif hand.second_chance is None:
                after = 0
        total += after * count
    return total / unseen.total()


def _choose_target(game: Game) -> int:
    decision = game.decision
    me = decision.player
    targets = [option.target for option in decision.options]
    opponents = [i for i in targets if i != me]

    def standing(i: int) -> int:
        return game.players[i].total + game.players[i].hand.score()

    if decision.card.kind is Kind.SECOND_CHANCE:
        return min(opponents, key=standing)  # help whoever is furthest behind
    if decision.card.kind is Kind.FREEZE:
        return max(opponents, key=standing)  # stop the leader
    # Flip Three helps a small hand and endangers a big one.
    if me in targets and len(game.players[me].hand.numbers) <= 2:
        return me
    return max(opponents, key=lambda i: (bust_chance(game, i), standing(i)))
