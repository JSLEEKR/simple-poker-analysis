"""Synchronous tournament simulation runner.

Runs a complete tournament with bot players only.
No delays, no WebSocket, no async — maximum speed.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from backend.core.bots.base_bot import BaseBot, BotAction, create_bot, BotConfig, BotDifficulty
from backend.core.engine.actions import Action, ActionType, PlayerState
from backend.core.engine.game_state import (
    GameEngine,
    GameState,
    Pot,
    Street,
    _active_seats,
    _living_seats,
    _get_player,
    _replace_player,
)
from backend.core.simulation.memory_guard import check_memory
from backend.core.simulation.schemas import (
    BotPlayerConfig,
    GameConfig,
    HandActionLog,
    HandLog,
    HandPlayerSnapshot,
    TournamentLog,
)

logger = logging.getLogger(__name__)

# Default blind structure
DEFAULT_BLIND_LEVELS: list[dict[str, Any]] = [
    {"level": 1, "sb": 25, "bb": 50},
    {"level": 2, "sb": 50, "bb": 100},
    {"level": 3, "sb": 75, "bb": 150},
    {"level": 4, "sb": 100, "bb": 200},
    {"level": 5, "sb": 150, "bb": 300},
    {"level": 6, "sb": 200, "bb": 400},
    {"level": 7, "sb": 300, "bb": 600},
    {"level": 8, "sb": 400, "bb": 800},
    {"level": 9, "sb": 500, "bb": 1000},
    {"level": 10, "sb": 1000, "bb": 2000},
]


class TournamentRunner:
    """Run a single tournament to completion (sync, no delays)."""

    def __init__(
        self,
        bots_config: list[BotPlayerConfig],
        starting_chips: int = 10000,
        blind_levels: list[dict[str, Any]] | None = None,
        blind_up_hands: int = 30,
        memory_limit_mb: int = 0,
    ) -> None:
        self.starting_chips = starting_chips
        self.blind_levels = blind_levels or list(DEFAULT_BLIND_LEVELS)
        self.blind_up_hands = blind_up_hands
        self.memory_limit_mb = memory_limit_mb

        # Create bot instances
        self.bots: dict[int, BaseBot] = {}
        self.bot_types: dict[int, str] = {}
        bot_configs = bots_config or []
        for i, bc in enumerate(bot_configs):
            seat = bc.seat if bc.seat > 0 else i + 1
            difficulty = BotDifficulty(bc.bot_type)
            config = BotConfig(
                difficulty=difficulty,
                think_delay_sec=0.0,
                is_enabled=True,
                is_implemented=True,
            )
            name = bc.player_name or f"Bot-{bc.bot_type}-{seat}"
            bot = create_bot(difficulty, config, seat, name)
            self.bots[seat] = bot
            self.bot_types[seat] = bc.bot_type

        # Logging
        self.hand_logs: list[HandLog] = []
        self.elimination_order: list[dict[str, Any]] = []

    def run(self) -> TournamentLog:
        """Execute the tournament and return the log."""
        from datetime import datetime, timezone

        started_at = datetime.now(tz=timezone.utc)

        # Build initial GameState
        if not self.bots:
            raise ValueError("Cannot run tournament with no bots")
        max_seat = max(self.bots.keys())
        seats = []
        for s in range(1, max_seat + 1):
            if s in self.bots:
                seats.append(PlayerState(
                    seat=s,
                    name=self.bots[s].name,
                    stack=self.starting_chips,
                    hole_cards=(),
                    is_active=True,
                    is_allin=False,
                    current_bet=0,
                    position="",
                    is_eliminated=False,
                ))
            else:
                seats.append(PlayerState(
                    seat=s,
                    name="",
                    stack=0,
                    hole_cards=(),
                    is_active=False,
                    is_allin=False,
                    current_bet=0,
                    position="",
                    is_eliminated=True,
                ))

        level_idx = 0
        sb = self.blind_levels[0]["sb"]
        bb = self.blind_levels[0]["bb"]

        gs = GameState(
            seats=tuple(seats),
            dealer_seat=list(self.bots.keys())[0],
            street=Street.PREFLOP,
            community_cards=(),
            pots=(Pot(amount=0, eligible_seats=frozenset()),),
            action_seat=0,
            min_raise=bb,
            last_raise_amount=bb,
            small_blind=sb,
            big_blind=bb,
            hand_number=0,
            deck=None,
            current_bet=0,
            acted_seats=frozenset(),
            hand_over=True,
        )

        engine = GameEngine()
        hand_number = 0

        while True:
            living = _living_seats(gs.seats)
            if len(living) <= 1:
                break

            # Blind level up
            if self.blind_up_hands > 0 and hand_number > 0 and hand_number % self.blind_up_hands == 0:
                level_idx = min(level_idx + 1, len(self.blind_levels) - 1)
                sb = self.blind_levels[level_idx]["sb"]
                bb = self.blind_levels[level_idx]["bb"]
                gs = replace(gs, small_blind=sb, big_blind=bb, min_raise=bb)

            # New hand
            hand_number += 1
            gs = replace(gs, hand_number=hand_number)
            gs = engine.new_hand(gs)

            # Record stacks before
            stacks_before = {ps.seat: ps.stack for ps in gs.seats}

            # Play the hand
            actions_log: list[HandActionLog] = []
            gs = self._play_hand(engine, gs, actions_log)

            # Record hand log
            self._record_hand(gs, hand_number, level_idx, stacks_before, actions_log)

            # Check eliminations
            for ps in gs.seats:
                if ps.stack <= 0 and not ps.is_eliminated and ps.seat in self.bots:
                    gs = replace(gs, seats=_replace_player(gs.seats, ps.seat, is_eliminated=True, is_active=False))
                    self.elimination_order.append({
                        "seat": ps.seat,
                        "name": ps.name,
                        "bot_type": self.bot_types.get(ps.seat, ""),
                        "hand_number": hand_number,
                        "rank": len(_living_seats(gs.seats)) + 1,
                    })

            # Memory check every 100 hands
            if self.memory_limit_mb > 0 and hand_number % 100 == 0:
                check_memory(self.memory_limit_mb)

        # Build final rankings
        final_rankings = self._build_rankings(gs)

        return TournamentLog(
            config=GameConfig(
                game_mode="tournament",
                starting_chips=self.starting_chips,
                small_blind=self.blind_levels[0]["sb"],
                big_blind=self.blind_levels[0]["bb"],
                max_players=max_seat,
                bots=[BotPlayerConfig(
                    seat=s, player_name=self.bots[s].name, bot_type=self.bot_types[s],
                ) for s in sorted(self.bots.keys())],
                blind_levels=self.blind_levels,
            ),
            hands=self.hand_logs,
            total_hands=hand_number,
            elimination_order=self.elimination_order,
            final_rankings=final_rankings,
            started_at=started_at,
            finished_at=datetime.now(tz=timezone.utc),
        )

    def _play_hand(
        self,
        engine: GameEngine,
        gs: GameState,
        actions_log: list[HandActionLog],
    ) -> GameState:
        """Play a single hand to completion."""
        max_iters = 200

        for _ in range(max_iters):
            if gs.hand_over:
                break

            if engine.is_betting_round_over(gs):
                if engine.all_remaining_allin(gs):
                    gs = engine.deal_remaining_community(gs)
                    break
                gs = engine.next_street(gs)
                if gs.street == Street.SHOWDOWN:
                    break
                continue

            seat = gs.action_seat
            if seat == 0:
                gs = engine.next_street(gs)
                if gs.street == Street.SHOWDOWN:
                    break
                continue

            # Get bot action
            valid_actions = engine.get_valid_actions(gs, seat)
            if not valid_actions:
                gs = engine.next_street(gs)
                if gs.street == Street.SHOWDOWN:
                    break
                continue

            bot = self.bots.get(seat)
            if bot is None:
                # No bot at this seat — auto-fold
                action = Action(type=ActionType.FOLD)
            else:
                try:
                    bot_action: BotAction = bot.decide_action(gs)
                    action = bot_action.action
                    reasoning = bot_action.reasoning
                except Exception:
                    action = Action(type=ActionType.FOLD)
                    reasoning = "error"
                else:
                    reasoning = bot_action.reasoning

            # Apply action
            try:
                player = _get_player(gs.seats, seat)
                actions_log.append(HandActionLog(
                    seat=seat,
                    player_name=player.name,
                    bot_type=self.bot_types.get(seat, ""),
                    position=player.position,
                    action_type=action.type.value,
                    amount=action.amount,
                    street=gs.street.value,
                    stack_before=player.stack,
                    pot_before=sum(p.amount for p in gs.pots),
                    reasoning=reasoning,
                    valid_actions=[a.value for a in valid_actions],
                ))
                gs = engine.apply_action(gs, seat, action)
            except (ValueError, IndexError):
                # Invalid action — try fallback
                fallback = valid_actions[0] if valid_actions else ActionType.FOLD
                try:
                    gs = engine.apply_action(gs, seat, Action(type=fallback))
                except Exception:
                    break

        # Resolve showdown if needed
        if not gs.hand_over and gs.street != Street.SHOWDOWN:
            gs = engine.deal_remaining_community(gs)

        if gs.street == Street.SHOWDOWN or engine.is_hand_over_by_folds(gs):
            try:
                result = engine.resolve_showdown(gs)
                gs = replace(gs, seats=result.new_seats, hand_over=True)
            except Exception:
                gs = replace(gs, hand_over=True)

        return gs

    def _record_hand(
        self,
        gs: GameState,
        hand_number: int,
        level_idx: int,
        stacks_before: dict[int, int],
        actions_log: list[HandActionLog],
    ) -> None:
        """Record hand to log."""
        players = []
        winners = []
        for ps in gs.seats:
            if ps.seat not in self.bots:
                continue
            sb = stacks_before.get(ps.seat, 0)
            players.append(HandPlayerSnapshot(
                seat=ps.seat,
                player_name=ps.name,
                bot_type=self.bot_types.get(ps.seat, ""),
                position=ps.position,
                hole_cards=[str(c) for c in ps.hole_cards] if ps.hole_cards else [],
                stack_before=sb,
                stack_after=ps.stack,
                net_profit=ps.stack - sb,
                is_winner=ps.stack > sb,
                went_to_showdown=gs.street == Street.SHOWDOWN and ps.is_active,
                is_eliminated=ps.is_eliminated,
            ))
            if ps.stack > sb:
                winners.append({"seat": ps.seat, "name": ps.name, "amount": ps.stack - sb})

        self.hand_logs.append(HandLog(
            hand_number=hand_number,
            dealer_seat=gs.dealer_seat,
            small_blind=gs.small_blind,
            big_blind=gs.big_blind,
            blind_level=level_idx + 1,
            community_cards=[str(c) for c in gs.community_cards],
            pot_total=sum(p.amount for p in gs.pots),
            players=players,
            actions=actions_log,
            winners=winners,
        ))

    def _build_rankings(self, gs: GameState) -> list[dict[str, Any]]:
        """Build final tournament rankings."""
        rankings: list[dict[str, Any]] = []

        # Living players ranked by stack (desc)
        living = [(ps.seat, ps.stack) for ps in gs.seats if not ps.is_eliminated and ps.seat in self.bots]
        living.sort(key=lambda x: x[1], reverse=True)
        for rank, (seat, stack) in enumerate(living, 1):
            rankings.append({
                "rank": rank,
                "seat": seat,
                "name": self.bots[seat].name,
                "bot_type": self.bot_types[seat],
                "final_stack": stack,
            })

        # Eliminated players in reverse elimination order
        for i, elim in enumerate(reversed(self.elimination_order)):
            rankings.append({
                "rank": len(living) + i + 1,
                "seat": elim["seat"],
                "name": elim["name"],
                "bot_type": elim["bot_type"],
                "final_stack": 0,
            })

        return rankings
