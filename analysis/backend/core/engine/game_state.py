"""Game state machine for No-Limit Texas Holdem tournament.

All state objects are frozen dataclasses (immutable).
GameEngine methods return new GameState instances, never mutating the input.
All monetary amounts are int -- no floats.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from backend.core.engine.actions import Action, ActionType, PlayerState
from backend.core.engine.deck import Card, Deck
from backend.core.engine.hand_evaluator import (
    HandResult,
    compare_hands,
    evaluate_hand,
)


class Street(str, Enum):
    """Betting round phases."""

    PREFLOP = "preflop"
    FLOP = "flop"
    TURN = "turn"
    RIVER = "river"
    SHOWDOWN = "showdown"


@dataclass(frozen=True)
class Pot:
    """A pot (main or side) with eligible seat numbers."""

    amount: int
    eligible_seats: frozenset[int]


@dataclass(frozen=True)
class ShowdownEntry:
    """A single showdown result for one seat."""

    seat: int
    hand_result: HandResult | None
    winnings: int


@dataclass(frozen=True)
class ShowdownResult:
    """Complete showdown results including pot distributions."""

    entries: tuple
    pots_awarded: tuple
    new_seats: tuple


@dataclass(frozen=True)
class GameState:
    """Complete snapshot of the game at any point in time."""

    seats: tuple  # tuple[PlayerState, ...] index 0-8 = seat 1-9
    dealer_seat: int
    street: Street
    community_cards: tuple  # tuple[Card, ...]
    pots: tuple  # tuple[Pot, ...]
    action_seat: int  # seat number whose turn it is (0 = no one)
    min_raise: int
    last_raise_amount: int
    small_blind: int
    big_blind: int
    hand_number: int
    deck: Deck | None  # None when state is serialized
    current_bet: int  # highest bet on current street
    acted_seats: frozenset[int]  # seats that have already acted this street
    hand_over: bool  # True if hand is resolved


# Position assignment tables by player count
_POSITIONS = {
    9: ["BTN", "SB", "BB", "UTG", "UTG+1", "UTG+2", "MP", "HJ", "CO"],
    8: ["BTN", "SB", "BB", "UTG", "UTG+1", "MP", "HJ", "CO"],
    7: ["BTN", "SB", "BB", "UTG", "MP", "HJ", "CO"],
    6: ["BTN", "SB", "BB", "UTG", "HJ", "CO"],
    5: ["BTN", "SB", "BB", "UTG", "CO"],
    4: ["BTN", "SB", "BB", "CO"],
    3: ["BTN", "SB", "BB"],
    2: ["BTN/SB", "BB"],
}


def _active_seats(seats: tuple) -> list[int]:
    """Return seat numbers (1-based) of non-eliminated players with stack > 0."""
    result = []
    for ps in seats:
        if not ps.is_eliminated and ps.stack > 0:
            result.append(ps.seat)
        elif not ps.is_eliminated and ps.stack == 0 and ps.is_allin:
            result.append(ps.seat)
    return result


def _living_seats(seats: tuple) -> list[int]:
    """Return seat numbers of non-eliminated players (stack > 0 or all-in)."""
    return [ps.seat for ps in seats if not ps.is_eliminated]


def _next_seat_clockwise(current: int, active: list[int]) -> int:
    """Find the next active seat clockwise from current (1-9 wrapping)."""
    if not active:
        return 0
    n = len(active)
    sorted_active = sorted(active)
    # Find the first seat after current in clockwise order
    for s in sorted_active:
        if s > current:
            return s
    # Wrap around
    return sorted_active[0]


def _get_player(seats: tuple, seat_num: int) -> PlayerState:
    """Get PlayerState by seat number (1-based)."""
    return seats[seat_num - 1]


def _replace_player(seats: tuple, seat_num: int, **kwargs) -> tuple:
    """Return new seats tuple with one player replaced."""
    seats_list = list(seats)
    old = seats_list[seat_num - 1]
    seats_list[seat_num - 1] = replace(old, **kwargs)
    return tuple(seats_list)


def _assign_positions(seats: tuple, dealer_seat: int) -> tuple:
    """Assign position labels based on dealer seat and active player count."""
    living = _living_seats(seats)
    count = len(living)
    if count < 2:
        return seats

    positions = _POSITIONS.get(count, _POSITIONS[9][:count])

    # Order seats clockwise starting from dealer
    ordered = []
    sorted_living = sorted(living)
    # Find dealer index
    dealer_idx = None
    for i, s in enumerate(sorted_living):
        if s == dealer_seat:
            dealer_idx = i
            break
    if dealer_idx is None:
        dealer_idx = 0

    # Rotate so dealer is first
    ordered = sorted_living[dealer_idx:] + sorted_living[:dealer_idx]

    seats_list = list(seats)
    for i, seat_num in enumerate(ordered):
        pos = positions[i] if i < len(positions) else "CO"
        old = seats_list[seat_num - 1]
        seats_list[seat_num - 1] = replace(old, position=pos)

    return tuple(seats_list)


def _collect_bets_into_pots(seats: tuple, existing_pots: tuple) -> tuple:
    """Collect current bets from all players into main/side pots.

    Uses the standard side-pot algorithm:
    Sort all-in amounts ascending. For each level, create a pot
    with contributions capped at that level from all eligible players.
    """
    # Gather all current bets
    bets = {}
    for ps in seats:
        if ps.current_bet > 0:
            bets[ps.seat] = ps.current_bet

    if not bets:
        return existing_pots

    # All players who contributed (even if folded, their bets are already in)
    # But folded players are not eligible for pots
    active_seats_set = set()
    for ps in seats:
        if ps.is_active or ps.is_allin:
            active_seats_set.add(ps.seat)

    # Find distinct bet levels from all-in players (and the max bet)
    all_bet_amounts = sorted(set(bets.values()))

    # Narrow existing pots' eligible_seats to only active/allin players.
    # This handles ante pots whose eligible_seats were set at hand start
    # (all living) but some players have since folded.
    new_pots = []
    for pot in existing_pots:
        narrowed = pot.eligible_seats & frozenset(active_seats_set)
        new_pots.append(Pot(amount=pot.amount, eligible_seats=narrowed if narrowed else pot.eligible_seats))
    remaining_bets = dict(bets)
    prev_level = 0

    for level in all_bet_amounts:
        if level <= prev_level:
            continue
        pot_amount = 0
        eligible = set()
        for seat_num, bet in list(remaining_bets.items()):
            contribution = min(bet, level - prev_level)
            pot_amount += contribution
            remaining_bets[seat_num] = bet - contribution
            if contribution > 0 and seat_num in active_seats_set:
                eligible.add(seat_num)
        if pot_amount > 0:
            # Try to merge with existing pot that has same eligible set
            merged = False
            for i, existing_pot in enumerate(new_pots):
                if existing_pot.eligible_seats == frozenset(eligible):
                    new_pots[i] = Pot(
                        amount=existing_pot.amount + pot_amount,
                        eligible_seats=existing_pot.eligible_seats,
                    )
                    merged = True
                    break
            if not merged:
                new_pots.append(Pot(amount=pot_amount, eligible_seats=frozenset(eligible)))
        prev_level = level

    return tuple(new_pots)


class GameEngine:
    """Pure-function game engine for No-Limit Texas Holdem.

    All methods return new GameState instances without mutating input.
    """

    def new_hand(self, state: GameState) -> GameState:
        """Start a new hand: rotate dealer, post blinds, deal hole cards."""
        living = _living_seats(state.seats)
        if len(living) < 2:
            raise ValueError("Need at least 2 living players to start a hand")

        # Rotate dealer to next living seat
        new_dealer = _next_seat_clockwise(state.dealer_seat, living)

        # Create a fresh deck and shuffle
        deck = Deck()
        deck.shuffle()

        # Reset all players for new hand
        seats_list = []
        for ps in state.seats:
            if ps.is_eliminated:
                seats_list.append(replace(
                    ps,
                    hole_cards=(),
                    is_active=False,
                    is_allin=False,
                    current_bet=0,
                    position="",
                ))
            elif ps.stack > 0:
                seats_list.append(replace(
                    ps,
                    hole_cards=(),
                    is_active=True,
                    is_allin=False,
                    current_bet=0,
                    position="",
                ))
            else:
                # Stack is 0 but not eliminated -- mark eliminated
                seats_list.append(replace(
                    ps,
                    hole_cards=(),
                    is_active=False,
                    is_allin=False,
                    current_bet=0,
                    position="",
                    is_eliminated=True,
                ))
        seats = tuple(seats_list)

        # Recalculate living seats after potential eliminations
        living = _living_seats(seats)
        if len(living) < 2:
            raise ValueError("Need at least 2 living players to start a hand")

        # Ensure dealer is still living
        if new_dealer not in living:
            new_dealer = _next_seat_clockwise(state.dealer_seat, living)

        # Assign positions
        seats = _assign_positions(seats, new_dealer)

        # Deal hole cards to living players
        for seat_num in living:
            cards = deck.deal(2)
            seats = _replace_player(seats, seat_num, hole_cards=tuple(cards))

        # Post blinds
        is_heads_up = len(living) == 2

        if is_heads_up:
            # Heads-up: BTN = SB
            sb_seat = new_dealer
            bb_seat = _next_seat_clockwise(sb_seat, living)
        else:
            sb_seat = _next_seat_clockwise(new_dealer, living)
            bb_seat = _next_seat_clockwise(sb_seat, living)

        sb = state.small_blind
        bb = state.big_blind

        # Post small blind
        sb_player = _get_player(seats, sb_seat)
        sb_amount = min(sb, sb_player.stack)
        sb_remaining = sb_player.stack - sb_amount
        sb_allin = sb_remaining == 0
        seats = _replace_player(
            seats, sb_seat,
            stack=sb_remaining,
            current_bet=sb_amount,
            is_allin=sb_allin,
            is_active=True,
        )

        # Post big blind
        bb_player = _get_player(seats, bb_seat)
        bb_amount = min(bb, bb_player.stack)
        bb_remaining = bb_player.stack - bb_amount
        bb_allin = bb_remaining == 0
        seats = _replace_player(
            seats, bb_seat,
            stack=bb_remaining,
            current_bet=bb_amount,
            is_allin=bb_allin,
        )
        if bb_allin:
            seats = _replace_player(seats, bb_seat, is_active=True)

        # Determine first actor preflop
        # Preflop: action starts at UTG (seat after BB), or in heads-up at SB/BTN
        # Filter out all-in players — they cannot act
        can_act = [s for s in living if not _get_player(seats, s).is_allin]
        if is_heads_up:
            if sb_seat in can_act:
                first_actor = sb_seat  # BTN/SB acts first preflop in heads-up
            elif bb_seat in can_act:
                first_actor = bb_seat  # SB is all-in, BB can still act
            else:
                first_actor = 0  # Both all-in from blinds
        else:
            if can_act:
                first_actor = _next_seat_clockwise(bb_seat, can_act)
            else:
                first_actor = 0  # All players all-in from blinds

        current_bet = max(sb_amount, bb_amount)

        return GameState(
            seats=seats,
            dealer_seat=new_dealer,
            street=Street.PREFLOP,
            community_cards=(),
            pots=(Pot(amount=0, eligible_seats=frozenset(living)),),
            action_seat=first_actor,
            min_raise=bb,
            last_raise_amount=bb,
            small_blind=state.small_blind,
            big_blind=state.big_blind,
            hand_number=state.hand_number + 1,
            deck=deck,
            current_bet=current_bet,
            acted_seats=frozenset(),
            hand_over=False,
        )

    def get_valid_actions(self, state: GameState, seat: int) -> list[ActionType]:
        """Determine which actions are legal for the given seat."""
        player = _get_player(state.seats, seat)

        if not player.is_active or player.is_allin or player.is_eliminated:
            return []

        if state.hand_over:
            return []

        if state.action_seat != seat:
            return []

        actions = [ActionType.FOLD]

        amount_to_call = state.current_bet - player.current_bet

        if amount_to_call == 0:
            actions.append(ActionType.CHECK)
        else:
            if player.stack > 0:
                actions.append(ActionType.CALL)

        # Raise: must have enough chips for min raise
        min_raise_to = state.current_bet + state.min_raise
        if player.stack + player.current_bet > state.current_bet:
            if player.stack + player.current_bet >= min_raise_to:
                actions.append(ActionType.RAISE)

        # All-in: always available if player has chips
        if player.stack > 0:
            actions.append(ActionType.ALLIN)

        return actions

    def apply_action(self, state: GameState, seat: int, action: Action) -> GameState:
        """Process a player action and return the new game state."""
        player = _get_player(state.seats, seat)

        if state.action_seat != seat:
            raise ValueError(f"Not seat {seat} turn, expected seat {state.action_seat}")

        valid = self.get_valid_actions(state, seat)
        if action.type not in valid:
            raise ValueError(f"Action {action.type} not valid. Valid: {valid}")

        seats = state.seats
        new_current_bet = state.current_bet
        new_min_raise = state.min_raise
        new_last_raise = state.last_raise_amount
        new_acted = state.acted_seats | {seat}

        if action.type == ActionType.FOLD:
            seats = _replace_player(seats, seat, is_active=False)

        elif action.type == ActionType.CHECK:
            pass  # No changes needed

        elif action.type == ActionType.CALL:
            amount_to_call = state.current_bet - player.current_bet
            actual_call = min(amount_to_call, player.stack)
            new_stack = player.stack - actual_call
            new_bet = player.current_bet + actual_call
            is_allin = new_stack == 0
            seats = _replace_player(
                seats, seat,
                stack=new_stack,
                current_bet=new_bet,
                is_allin=is_allin,
            )

        elif action.type == ActionType.RAISE:
            # action.amount is the total bet size
            raise_to = action.amount
            if raise_to < state.current_bet + state.min_raise:
                raise_to = state.current_bet + state.min_raise

            additional = raise_to - player.current_bet
            if additional > player.stack:
                additional = player.stack
                raise_to = player.current_bet + additional

            new_stack = player.stack - additional
            is_allin = new_stack == 0

            raise_increment = raise_to - state.current_bet
            if raise_increment > new_last_raise:
                new_min_raise = raise_increment
                new_last_raise = raise_increment

            new_current_bet = raise_to

            seats = _replace_player(
                seats, seat,
                stack=new_stack,
                current_bet=raise_to,
                is_allin=is_allin,
            )
            # When someone raises, only they have acted at this bet level
            new_acted = {seat}

        elif action.type == ActionType.ALLIN:
            allin_amount = player.stack
            new_total_bet = player.current_bet + allin_amount

            if new_total_bet > state.current_bet:
                raise_increment = new_total_bet - state.current_bet
                if raise_increment >= state.min_raise:
                    # Full raise — update min raise
                    new_min_raise = raise_increment
                    new_last_raise = raise_increment
                # Always reopen action when bet increases (full or incomplete all-in)
                new_acted = {seat}
                new_current_bet = new_total_bet

            seats = _replace_player(
                seats, seat,
                stack=0,
                current_bet=new_total_bet,
                is_allin=True,
            )

        # Find next actor
        next_actor = self._find_next_actor(seats, seat, new_current_bet, new_acted)

        # Check if the hand is over (everyone folded or only one non-folded)
        active_players = [ps for ps in seats if ps.is_active and not ps.is_eliminated]
        non_allin_active = [ps for ps in active_players if not ps.is_allin]

        hand_over = False

        if len(active_players) <= 1:
            hand_over = True
            next_actor = 0
        elif next_actor == 0:
            # Betting round is over
            hand_over = False

        return GameState(
            seats=seats,
            dealer_seat=state.dealer_seat,
            street=state.street,
            community_cards=state.community_cards,
            pots=state.pots,
            action_seat=next_actor,
            min_raise=new_min_raise,
            last_raise_amount=new_last_raise,
            small_blind=state.small_blind,
            big_blind=state.big_blind,
            hand_number=state.hand_number,
            deck=state.deck,
            current_bet=new_current_bet,
            acted_seats=new_acted if next_actor != 0 else frozenset(),
            hand_over=hand_over,
        )

    def _find_next_actor(
        self, seats: tuple, current_seat: int, current_bet: int, acted: frozenset
    ) -> int:
        """Find the next seat that needs to act, or 0 if round is done."""
        active = []
        for ps in seats:
            if ps.is_active and not ps.is_allin and not ps.is_eliminated:
                active.append(ps.seat)

        if len(active) <= 1:
            # Check if there is only one non-allin active player and no one left to act
            # If all others are all-in or folded, round is done
            remaining_to_act = [s for s in active if s not in acted]
            if not remaining_to_act:
                return 0
            # Only 1 player can act
            if len(active) == 1:
                p = _get_player(seats, active[0])
                if p.current_bet == current_bet and active[0] in acted:
                    return 0

        # Find the next seat clockwise that still needs to act
        sorted_active = sorted(active)
        n = len(sorted_active)
        if n == 0:
            return 0

        # Start searching from the seat after current_seat
        start_idx = 0
        for i, s in enumerate(sorted_active):
            if s > current_seat:
                start_idx = i
                break
        else:
            start_idx = 0

        for offset in range(n):
            idx = (start_idx + offset) % n
            candidate = sorted_active[idx]
            p = _get_player(seats, candidate)
            # Player needs to act if:
            # 1. They have not acted yet at this bet level, OR
            # 2. Their bet does not match current_bet (and they are not all-in)
            if candidate not in acted:
                return candidate
            if p.current_bet < current_bet and not p.is_allin:
                return candidate

        return 0

    def next_street(self, state: GameState) -> GameState:
        """Advance to the next street, dealing community cards and resetting bets."""
        # Collect bets into pots first
        pots = _collect_bets_into_pots(state.seats, state.pots)

        # Reset current bets for all players
        seats_list = []
        for ps in state.seats:
            seats_list.append(replace(ps, current_bet=0))
        seats = tuple(seats_list)

        deck = state.deck
        community = list(state.community_cards)

        if state.street == Street.PREFLOP:
            new_street = Street.FLOP
            community.extend(deck.deal(3))
        elif state.street == Street.FLOP:
            new_street = Street.TURN
            community.extend(deck.deal(1))
        elif state.street == Street.TURN:
            new_street = Street.RIVER
            community.extend(deck.deal(1))
        elif state.street == Street.RIVER:
            new_street = Street.SHOWDOWN
            return GameState(
                seats=seats,
                dealer_seat=state.dealer_seat,
                street=new_street,
                community_cards=tuple(community),
                pots=pots,
                action_seat=0,
                min_raise=state.big_blind,
                last_raise_amount=state.big_blind,
                small_blind=state.small_blind,
                big_blind=state.big_blind,
                hand_number=state.hand_number,
                deck=deck,
                current_bet=0,
                acted_seats=frozenset(),
                hand_over=True,
            )
        else:
            raise ValueError(f"Cannot advance from street {state.street}")

        # Determine first actor postflop: first active seat after dealer
        living = _living_seats(seats)
        can_act = [s for s in living
                   if _get_player(seats, s).is_active
                   and not _get_player(seats, s).is_allin]

        if len(can_act) < 2:
            # Not enough players to bet -- deal remaining and go to showdown
            first_actor = 0
        else:
            is_heads_up = len(living) == 2
            if is_heads_up:
                # Heads-up postflop: BB acts first (not the BTN/SB)
                bb_seat = _next_seat_clockwise(state.dealer_seat, living)
                if bb_seat in can_act:
                    first_actor = bb_seat
                else:
                    first_actor = _next_seat_clockwise(state.dealer_seat, can_act)
            else:
                first_actor = _next_seat_clockwise(state.dealer_seat, can_act)

        return GameState(
            seats=seats,
            dealer_seat=state.dealer_seat,
            street=new_street,
            community_cards=tuple(community),
            pots=pots,
            action_seat=first_actor,
            min_raise=state.big_blind,
            last_raise_amount=state.big_blind,
            small_blind=state.small_blind,
            big_blind=state.big_blind,
            hand_number=state.hand_number,
            deck=deck,
            current_bet=0,
            acted_seats=frozenset(),
            hand_over=first_actor == 0,
        )

    def resolve_showdown(self, state: GameState) -> ShowdownResult:
        """Evaluate hands and distribute pots at showdown."""
        # Collect any remaining bets into pots
        pots = _collect_bets_into_pots(state.seats, state.pots)

        seats = state.seats
        community = list(state.community_cards)

        # Check if only one active player (everyone else folded)
        active_players = [ps for ps in seats if ps.is_active and not ps.is_eliminated]

        if len(active_players) == 1:
            # Everyone folded to one player
            winner = active_players[0]
            total = sum(p.amount for p in pots)
            new_seats = _replace_player(
                seats, winner.seat,
                stack=winner.stack + total,
            )
            entry = ShowdownEntry(
                seat=winner.seat,
                hand_result=None,
                winnings=total,
            )
            pot_awards = tuple(
                (pot, [winner.seat]) for pot in pots
            )
            return ShowdownResult(
                entries=(entry,),
                pots_awarded=pot_awards,
                new_seats=new_seats,
            )

        # Evaluate hands for all active players
        hand_results = {}
        for ps in active_players:
            all_cards = list(ps.hole_cards) + community
            if len(all_cards) >= 5:
                hand_results[ps.seat] = evaluate_hand(all_cards)

        # Distribute each pot
        total_winnings = {}
        pot_awards = []

        for pot in pots:
            eligible = [s for s in pot.eligible_seats if s in hand_results]
            if not eligible:
                # No eligible players with hands (should not happen normally)
                # Give to first active player
                if active_players:
                    eligible = [active_players[0].seat]
                else:
                    continue

            # Find the best hand(s) among eligible
            best_seats = [eligible[0]]
            best_hand = hand_results.get(eligible[0])

            for s in eligible[1:]:
                h = hand_results.get(s)
                if h is None:
                    continue
                if best_hand is None:
                    best_hand = h
                    best_seats = [s]
                    continue
                cmp = compare_hands(h, best_hand)
                if cmp > 0:
                    best_hand = h
                    best_seats = [s]
                elif cmp == 0:
                    best_seats.append(s)

            # Split pot evenly among winners (remainder to earliest seat)
            share = pot.amount // len(best_seats)
            remainder = pot.amount % len(best_seats)

            for i, s in enumerate(sorted(best_seats)):
                w = share + (1 if i < remainder else 0)
                total_winnings[s] = total_winnings.get(s, 0) + w

            pot_awards.append((pot, best_seats))

        # Update stacks
        new_seats = seats
        entries = []
        for s, w in total_winnings.items():
            player = _get_player(new_seats, s)
            new_seats = _replace_player(new_seats, s, stack=player.stack + w)
            entries.append(ShowdownEntry(
                seat=s,
                hand_result=hand_results.get(s),
                winnings=w,
            ))

        # Add non-winning active players with 0 winnings
        for ps in active_players:
            if ps.seat not in total_winnings:
                entries.append(ShowdownEntry(
                    seat=ps.seat,
                    hand_result=hand_results.get(ps.seat),
                    winnings=0,
                ))

        entries.sort(key=lambda e: e.winnings, reverse=True)

        return ShowdownResult(
            entries=tuple(entries),
            pots_awarded=tuple(pot_awards),
            new_seats=new_seats,
        )

    def is_betting_round_over(self, state: GameState) -> bool:
        """Check if the current betting round is complete."""
        if state.hand_over:
            return True
        if state.action_seat == 0:
            return True
        return False

    def is_hand_over_by_folds(self, state: GameState) -> bool:
        """Check if all but one player has folded."""
        active = [ps for ps in state.seats if ps.is_active and not ps.is_eliminated]
        return len(active) <= 1

    def all_remaining_allin(self, state: GameState) -> bool:
        """Check if all remaining active players are all-in (no more betting possible)."""
        # Someone still needs to act — betting round not resolved yet
        if state.action_seat != 0:
            return False
        active = [ps for ps in state.seats if ps.is_active and not ps.is_eliminated]
        can_act = [ps for ps in active if not ps.is_allin]
        return len(can_act) <= 1 and len(active) >= 2

    def deal_remaining_community(self, state: GameState) -> GameState:
        """Deal remaining community cards when all players are all-in."""
        deck = state.deck
        community = list(state.community_cards)

        if state.street == Street.PREFLOP:
            community.extend(deck.deal(3))  # flop
            community.extend(deck.deal(1))  # turn
            community.extend(deck.deal(1))  # river
        elif state.street == Street.FLOP:
            community.extend(deck.deal(1))  # turn
            community.extend(deck.deal(1))  # river
        elif state.street == Street.TURN:
            community.extend(deck.deal(1))  # river

        # Collect bets into pots
        pots = _collect_bets_into_pots(state.seats, state.pots)
        seats_list = [replace(ps, current_bet=0) for ps in state.seats]

        return GameState(
            seats=tuple(seats_list),
            dealer_seat=state.dealer_seat,
            street=Street.SHOWDOWN,
            community_cards=tuple(community),
            pots=pots,
            action_seat=0,
            min_raise=state.big_blind,
            last_raise_amount=state.big_blind,
            small_blind=state.small_blind,
            big_blind=state.big_blind,
            hand_number=state.hand_number,
            deck=deck,
            current_bet=0,
            acted_seats=frozenset(),
            hand_over=True,
        )
