"""Synchronous cash game simulation runner.

Runs a fixed number of hands at a fixed blind level.
Players auto-rebuy from their bankroll when busted.
No delays, no WebSocket — maximum speed.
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


class CashGameRunner:
    """Run a cash game session for a fixed number of hands (sync, no delays)."""

    def __init__(
        self,
        bots_config: list[BotPlayerConfig],
        small_blind: int = 25,
        big_blind: int = 50,
        buy_in_stack: int = 10000,
        total_bankroll: int = 100000,
        num_hands: int = 500,
        max_players: int = 6,
        auto_rebuy: bool = True,
        memory_limit_mb: int = 0,
        rake_pct: float = 0.0,
    ) -> None:
        self.small_blind = small_blind
        self.big_blind = big_blind
        self.buy_in_stack = buy_in_stack
        self.total_bankroll = total_bankroll
        self.num_hands = num_hands
        self.max_players = max_players
        self.auto_rebuy = auto_rebuy
        self.memory_limit_mb = memory_limit_mb
        self.rake_pct = min(rake_pct, 0.02)  # Cap at 2%

        # Create bot instances
        self.bots: dict[int, BaseBot] = {}
        self.bot_types: dict[int, str] = {}
        bot_configs = bots_config or []
        for i, bc in enumerate(bot_configs):
            seat = bc.seat if bc.seat > 0 else i + 1
            if seat > max_players:
                break
            difficulty = BotDifficulty(bc.bot_type)
            config = BotConfig(
                difficulty=difficulty,
                think_delay_sec=0.0,
                is_enabled=True,
                is_implemented=True,
                custom_params=bc.custom_params if bc.custom_params else {},
            )
            name = bc.player_name or f"Bot-{bc.bot_type}-{seat}"
            bot = create_bot(difficulty, config, seat, name)
            self.bots[seat] = bot
            self.bot_types[seat] = bc.bot_type

        # Bankroll tracking (remaining bankroll, excluding current stack)
        self.bankrolls: dict[int, int] = {
            s: total_bankroll - buy_in_stack for s in self.bots
        }
        self.total_invested: dict[int, int] = {s: buy_in_stack for s in self.bots}
        self.rebuy_count: dict[int, int] = {s: 0 for s in self.bots}
        self.total_rake_collected: int = 0

        # Logging
        self.hand_logs: list[HandLog] = []

    def run(self) -> TournamentLog:
        """Execute the cash game session and return the log."""
        from datetime import datetime, timezone

        started_at = datetime.now(tz=timezone.utc)

        # Build initial GameState
        seats = []
        for s in range(1, self.max_players + 1):
            if s in self.bots:
                seats.append(PlayerState(
                    seat=s,
                    name=self.bots[s].name,
                    stack=self.buy_in_stack,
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

        gs = GameState(
            seats=tuple(seats),
            dealer_seat=list(self.bots.keys())[0],
            street=Street.PREFLOP,
            community_cards=(),
            pots=(Pot(amount=0, eligible_seats=frozenset()),),
            action_seat=0,
            min_raise=self.big_blind,
            last_raise_amount=self.big_blind,
            small_blind=self.small_blind,
            big_blind=self.big_blind,
            hand_number=0,
            deck=None,
            current_bet=0,
            acted_seats=frozenset(),
            hand_over=True,
        )

        engine = GameEngine()

        for hand_num in range(1, self.num_hands + 1):
            # Handle rebuys for busted players
            gs = self._handle_rebuys(gs)

            # Check if enough players to play
            active = [s for s in self.bots if _get_player(gs.seats, s).stack > 0]
            if len(active) < 2:
                break

            # New hand
            gs = replace(gs, hand_number=hand_num)
            gs = engine.new_hand(gs)

            stacks_before = {ps.seat: ps.stack for ps in gs.seats}

            # Play the hand
            actions_log: list[HandActionLog] = []
            gs = self._play_hand(engine, gs, actions_log)

            # Apply rake
            rake_amount = 0
            if self.rake_pct > 0:
                gs, rake_amount = self._apply_rake(gs, stacks_before)

            # Record
            self._record_hand(gs, hand_num, stacks_before, actions_log, rake_amount)

            # Memory check
            if self.memory_limit_mb > 0 and hand_num % 100 == 0:
                check_memory(self.memory_limit_mb)

        # Build final rankings (by profit)
        final_rankings = self._build_rankings(gs)

        return TournamentLog(
            config=GameConfig(
                game_mode=f"cash_{self.max_players}max",
                starting_chips=self.buy_in_stack,
                small_blind=self.small_blind,
                big_blind=self.big_blind,
                max_players=self.max_players,
                bots=[BotPlayerConfig(
                    seat=s, player_name=self.bots[s].name, bot_type=self.bot_types[s],
                ) for s in sorted(self.bots.keys())],
                total_bankroll=self.total_bankroll,
                num_hands=self.num_hands,
                auto_rebuy=self.auto_rebuy,
                rake_pct=self.rake_pct,
            ),
            hands=self.hand_logs,
            total_hands=len(self.hand_logs),
            final_rankings=final_rankings,
            started_at=started_at,
            finished_at=datetime.now(tz=timezone.utc),
        )

    def _handle_rebuys(self, gs: GameState) -> GameState:
        """Rebuy busted players from their bankroll."""
        if not self.auto_rebuy:
            return gs

        for seat in self.bots:
            player = _get_player(gs.seats, seat)
            if player.stack <= 0 and self.bankrolls[seat] >= self.buy_in_stack:
                # Rebuy
                self.bankrolls[seat] -= self.buy_in_stack
                self.total_invested[seat] += self.buy_in_stack
                self.rebuy_count[seat] += 1
                gs = replace(gs, seats=_replace_player(
                    gs.seats, seat,
                    stack=self.buy_in_stack,
                    is_active=True,
                    is_eliminated=False,
                    is_allin=False,
                ))

        return gs

    def _play_hand(
        self,
        engine: GameEngine,
        gs: GameState,
        actions_log: list[HandActionLog],
    ) -> GameState:
        """Play a single hand to completion (identical to tournament)."""
        max_iters = 200

        # Clear action history for all bots at hand start
        for b in self.bots.values():
            b._action_history = []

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

            valid_actions = engine.get_valid_actions(gs, seat)
            if not valid_actions:
                gs = engine.next_street(gs)
                if gs.street == Street.SHOWDOWN:
                    break
                continue

            bot = self.bots.get(seat)
            if bot is None:
                action = Action(type=ActionType.FOLD)
                reasoning = "no bot"
            else:
                try:
                    bot_action: BotAction = bot.decide_action(gs)
                    action = bot_action.action
                    reasoning = bot_action.reasoning
                except Exception:
                    action = Action(type=ActionType.FOLD)
                    reasoning = "error"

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
                # Inject action history into all bots for opponent modeling
                history_snapshot = [
                    {"seat_number": a.seat, "action_type": a.action_type,
                     "street": a.street, "amount": a.amount}
                    for a in actions_log
                ]
                for b in self.bots.values():
                    b._action_history = history_snapshot
                gs = engine.apply_action(gs, seat, action)
            except (ValueError, IndexError):
                fallback = valid_actions[0] if valid_actions else ActionType.FOLD
                try:
                    gs = engine.apply_action(gs, seat, Action(type=fallback))
                except Exception:
                    break

        if not gs.hand_over and gs.street != Street.SHOWDOWN:
            gs = engine.deal_remaining_community(gs)

        if gs.street == Street.SHOWDOWN or engine.is_hand_over_by_folds(gs):
            try:
                result = engine.resolve_showdown(gs)
                gs = replace(gs, seats=result.new_seats, hand_over=True)
            except Exception:
                gs = replace(gs, hand_over=True)

        return gs

    def _apply_rake(
        self,
        gs: GameState,
        stacks_before: dict[int, int],
    ) -> tuple[GameState, int]:
        """Deduct rake from winners' winnings proportionally. Returns (new_gs, rake_amount)."""
        pot_total = sum(p.amount for p in gs.pots)
        rake = int(pot_total * self.rake_pct)
        if rake <= 0:
            return gs, 0

        # Find winners and their winnings
        winner_winnings: dict[int, int] = {}
        for ps in gs.seats:
            if ps.seat not in self.bots:
                continue
            profit = ps.stack - stacks_before.get(ps.seat, 0)
            if profit > 0:
                winner_winnings[ps.seat] = profit

        total_winnings = sum(winner_winnings.values())
        if total_winnings <= 0:
            return gs, 0

        # Distribute rake proportionally among winners
        rake_remaining = rake
        new_seats = list(gs.seats)
        for i, ps in enumerate(new_seats):
            if ps.seat in winner_winnings:
                share = int(rake * winner_winnings[ps.seat] / total_winnings)
                share = min(share, rake_remaining)
                new_seats[i] = replace(ps, stack=ps.stack - share)
                rake_remaining -= share

        # Handle rounding remainder: deduct from the biggest winner
        if rake_remaining > 0 and winner_winnings:
            biggest = max(winner_winnings, key=lambda s: winner_winnings[s])
            for i, ps in enumerate(new_seats):
                if ps.seat == biggest:
                    new_seats[i] = replace(ps, stack=ps.stack - rake_remaining)
                    break

        self.total_rake_collected += rake
        return replace(gs, seats=tuple(new_seats)), rake

    def _record_hand(
        self,
        gs: GameState,
        hand_number: int,
        stacks_before: dict[int, int],
        actions_log: list[HandActionLog],
        rake_collected: int = 0,
    ) -> None:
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
            ))
            if ps.stack > sb:
                winners.append({"seat": ps.seat, "name": ps.name, "amount": ps.stack - sb})

        self.hand_logs.append(HandLog(
            hand_number=hand_number,
            dealer_seat=gs.dealer_seat,
            small_blind=gs.small_blind,
            big_blind=gs.big_blind,
            community_cards=[str(c) for c in gs.community_cards],
            pot_total=sum(p.amount for p in gs.pots),
            rake_collected=rake_collected,
            players=players,
            actions=actions_log,
            winners=winners,
        ))

    def _build_rankings(self, gs: GameState) -> list[dict[str, Any]]:
        """Rank players by net profit (current stack + remaining bankroll - total invested)."""
        rankings = []
        for seat in sorted(self.bots.keys()):
            player = _get_player(gs.seats, seat)
            net = player.stack + self.bankrolls[seat] - (self.total_bankroll)
            rankings.append({
                "rank": 0,
                "seat": seat,
                "name": self.bots[seat].name,
                "bot_type": self.bot_types[seat],
                "final_stack": player.stack,
                "net_profit": net,
                "total_invested": self.total_invested[seat],
                "rebuys": self.rebuy_count[seat],
            })

        rankings.sort(key=lambda r: r["net_profit"], reverse=True)
        for i, r in enumerate(rankings):
            r["rank"] = i + 1

        return rankings
