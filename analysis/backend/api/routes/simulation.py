"""Simulation management API routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.config import LOG_DIR, DEFAULT_MEMORY_LIMIT_MB, DEFAULT_NUM_WORKERS
from backend.core.simulation.runner import SimConfig, get_runner

router = APIRouter()


# ── Request schemas ──────────────────────────────────────────────


class BotEntry(BaseModel):
    seat: int
    player_name: str = ""
    bot_type: str = "random"
    behavior: str = ""


class SimulationStartRequest(BaseModel):
    game_mode: str = "tournament"  # tournament / cash_6max / cash_9max
    bots: list[BotEntry] = Field(default_factory=list)
    num_games: int = 100
    num_workers: int = DEFAULT_NUM_WORKERS
    memory_limit_mb: int = DEFAULT_MEMORY_LIMIT_MB
    # Tournament
    starting_chips: int = 10000
    blind_levels: list[dict[str, Any]] | None = None
    blind_up_hands: int = 30
    # Cash game
    small_blind: int = 25
    big_blind: int = 50
    buy_in_stack: int = 10000
    total_bankroll: int = 100000
    num_hands: int = 500
    auto_rebuy: bool = True
    rake_pct: float = 0.0


# ── Endpoints ────────────────────────────────────────────────────


@router.post("/start")
async def start_simulation(req: SimulationStartRequest) -> dict[str, Any]:
    """Start a new simulation run."""
    runner = get_runner(LOG_DIR)

    if runner.status["running"]:
        raise HTTPException(status_code=409, detail="Simulation already running")

    config = SimConfig(
        game_mode=req.game_mode,
        bots=[b.model_dump() for b in req.bots],
        num_games=req.num_games,
        num_workers=req.num_workers,
        memory_limit_mb=req.memory_limit_mb,
        starting_chips=req.starting_chips,
        blind_levels=req.blind_levels,
        blind_up_hands=req.blind_up_hands,
        small_blind=req.small_blind,
        big_blind=req.big_blind,
        buy_in_stack=req.buy_in_stack,
        total_bankroll=req.total_bankroll,
        num_hands=req.num_hands,
        auto_rebuy=req.auto_rebuy,
        rake_pct=req.rake_pct,
    )

    session_id = runner.start(config)
    return {"session_id": session_id, "status": "started"}


@router.get("/status")
async def get_status() -> dict[str, Any]:
    """Get current simulation status."""
    runner = get_runner(LOG_DIR)
    return runner.status


@router.post("/stop")
async def stop_simulation() -> dict[str, str]:
    """Stop the running simulation."""
    runner = get_runner(LOG_DIR)
    if not runner.status["running"]:
        raise HTTPException(status_code=409, detail="No simulation running")
    runner.stop()
    return {"status": "stopped"}


@router.get("/errors")
async def get_errors() -> dict[str, Any]:
    """Get error details from the last simulation run."""
    runner = get_runner(LOG_DIR)
    s = runner.status
    return {
        "games_failed": s.get("games_failed", 0),
        "errors": s.get("errors", []),
    }
