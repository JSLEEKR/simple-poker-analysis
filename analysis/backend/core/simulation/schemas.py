"""Pydantic schemas for simulation logging.

Covers both tournament and cash-game log formats so that the analysis
layer can consume results from either game mode uniformly.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ── Per-hand logging ────────────────────────────────────────────


class HandActionLog(BaseModel):
    """Single action within a hand."""

    seat: int
    player_name: str = ""
    bot_type: str = ""
    position: str = ""
    action_type: str  # fold / check / call / raise / allin
    amount: int = 0
    street: str = ""
    stack_before: int = 0
    pot_before: int = 0
    reasoning: str = ""
    valid_actions: list[str] = Field(default_factory=list)
    think_time_ms: float = 0.0


class HandPlayerSnapshot(BaseModel):
    """Player state at end of a hand."""

    seat: int
    player_name: str = ""
    bot_type: str = ""
    position: str = ""
    hole_cards: list[str] = Field(default_factory=list)
    stack_before: int = 0
    stack_after: int = 0
    net_profit: int = 0
    is_winner: bool = False
    went_to_showdown: bool = False
    is_eliminated: bool = False


class HandLog(BaseModel):
    """Complete record for one hand."""

    hand_number: int
    dealer_seat: int = 0
    small_blind: int = 0
    big_blind: int = 0
    blind_level: int = 0
    community_cards: list[str] = Field(default_factory=list)
    pot_total: int = 0
    rake_collected: int = 0
    players: list[HandPlayerSnapshot] = Field(default_factory=list)
    actions: list[HandActionLog] = Field(default_factory=list)
    winners: list[dict[str, Any]] = Field(default_factory=list)


# ── Game-level logging ──────────────────────────────────────────


class BotPlayerConfig(BaseModel):
    """Bot configuration snapshot for a game."""

    seat: int
    player_name: str = ""
    bot_type: str = ""
    behavior: str = ""
    custom_params: dict[str, Any] = Field(default_factory=dict)


class GameConfig(BaseModel):
    """Configuration snapshot for one game."""

    game_mode: str = "tournament"  # tournament / cash_6max / cash_9max
    starting_chips: int = 10000
    small_blind: int = 25
    big_blind: int = 50
    max_players: int = 9
    bots: list[BotPlayerConfig] = Field(default_factory=list)
    # Cash-game specific
    total_bankroll: int = 0
    num_hands: int = 0
    auto_rebuy: bool = True
    # Rake
    rake_pct: float = 0.0
    # Tournament specific
    blind_levels: list[dict[str, Any]] = Field(default_factory=list)
    blind_up_seconds: int = 60


class TournamentLog(BaseModel):
    """Complete record for one tournament or cash-game session."""

    config: GameConfig = Field(default_factory=GameConfig)
    hands: list[HandLog] = Field(default_factory=list)
    total_hands: int = 0
    elimination_order: list[dict[str, Any]] = Field(default_factory=list)
    final_rankings: list[dict[str, Any]] = Field(default_factory=list)
    reentry_events: list[dict[str, Any]] = Field(default_factory=list)
    started_at: datetime = Field(default_factory=lambda: datetime.now(tz=timezone.utc))
    finished_at: datetime | None = None
    # Cash-game extras
    bankroll_history: list[dict[str, Any]] = Field(default_factory=list)


# ── Analysis result models ──────────────────────────────────────


class AnomalyType(str, Enum):
    FOLD_MONSTER = "fold_monster"
    CALL_WITH_AIR = "call_with_air"
    NO_RAISE_PREMIUM = "no_raise_premium"
    FOLD_TO_SMALL_BET = "fold_to_small_bet"
    NEVER_BLUFF = "never_bluff"
    ALWAYS_BLUFF = "always_bluff"
    CHECK_NUTS_RIVER = "check_nuts_river"
    LIMP_PREMIUM = "limp_premium"
    OVERBET_WEAK = "overbet_weak"
    PASSIVE_POSTFLOP = "passive_postflop"
    BAD_ALLIN_CALL = "bad_allin_call"


class Anomaly(BaseModel):
    """A single detected anomaly."""

    anomaly_type: AnomalyType
    severity: str  # "low", "medium", "high"
    hand_number: int
    seat: int
    player_name: str
    bot_type: str
    description: str
    context: dict


class AnalysisReport(BaseModel):
    """Complete analysis report for a simulation run."""

    total_hands: int
    total_anomalies: int
    anomalies_by_type: dict[str, int]
    anomalies_by_bot: dict[str, int]
    anomalies: list[Anomaly]
    bot_stats: dict[str, dict]
