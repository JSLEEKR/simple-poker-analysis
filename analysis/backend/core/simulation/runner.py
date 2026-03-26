"""Multi-game simulation orchestrator.

Uses ProcessPoolExecutor for true CPU parallelism.
Each worker runs one complete game (tournament or cash) and writes
its log to disk, keeping memory footprint low.
"""

from __future__ import annotations

import json
import logging
import multiprocessing
import sys
import time
import traceback
import uuid
from concurrent.futures import ProcessPoolExecutor, as_completed, Future
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from backend.core.simulation.schemas import (
    BotPlayerConfig,
    TournamentLog,
)

logger = logging.getLogger(__name__)

# Windows requires freeze_support for ProcessPoolExecutor
if sys.platform == "win32":
    multiprocessing.freeze_support()


# ── Configuration ────────────────────────────────────────────────


class SimConfig:
    """Configuration for a simulation run."""

    def __init__(
        self,
        game_mode: str = "tournament",  # tournament / cash_6max / cash_9max
        bots: list[dict[str, Any]] | None = None,
        # Common
        num_games: int = 100,
        num_workers: int = 4,
        memory_limit_mb: int = 512,
        # Tournament
        starting_chips: int = 10000,
        blind_levels: list[dict[str, Any]] | None = None,
        blind_up_hands: int = 30,
        # Cash game
        small_blind: int = 25,
        big_blind: int = 50,
        buy_in_stack: int = 10000,
        total_bankroll: int = 100000,
        num_hands: int = 500,
        auto_rebuy: bool = True,
        rake_pct: float = 0.0,
    ) -> None:
        self.game_mode = game_mode
        self.bots = bots or []
        self.num_games = num_games
        self.num_workers = num_workers
        self.memory_limit_mb = memory_limit_mb
        self.starting_chips = starting_chips
        self.blind_levels = blind_levels
        self.blind_up_hands = blind_up_hands
        self.small_blind = small_blind
        self.big_blind = big_blind
        self.buy_in_stack = buy_in_stack
        self.total_bankroll = total_bankroll
        self.num_hands = num_hands
        self.auto_rebuy = auto_rebuy
        self.rake_pct = rake_pct

    def bot_configs(self) -> list[BotPlayerConfig]:
        return [BotPlayerConfig(**b) for b in self.bots]


# ── Worker function (runs in separate process) ──────────────────


def _run_single_game(
    config_dict: dict[str, Any],
    game_index: int,
    log_dir: str,
) -> dict[str, Any]:
    """Run one game and write log to disk. Returns summary dict."""
    try:
        config = SimConfig(**config_dict)
        bot_configs = config.bot_configs()

        start = time.monotonic()

        if config.game_mode == "tournament":
            from backend.core.simulation.tournament import TournamentRunner
            runner = TournamentRunner(
                bots_config=bot_configs,
                starting_chips=config.starting_chips,
                blind_levels=config.blind_levels,
                blind_up_hands=config.blind_up_hands,
                memory_limit_mb=config.memory_limit_mb,
            )
        else:
            from backend.core.simulation.cash_game import CashGameRunner
            max_players = 6 if "6" in config.game_mode else 9
            runner = CashGameRunner(
                bots_config=bot_configs,
                small_blind=config.small_blind,
                big_blind=config.big_blind,
                buy_in_stack=config.buy_in_stack,
                total_bankroll=config.total_bankroll,
                num_hands=config.num_hands,
                max_players=max_players,
                auto_rebuy=config.auto_rebuy,
                memory_limit_mb=config.memory_limit_mb,
                rake_pct=config.rake_pct,
            )

        log: TournamentLog = runner.run()

        elapsed = time.monotonic() - start

        # Write log to disk immediately
        log_path = Path(log_dir)
        log_path.mkdir(parents=True, exist_ok=True)
        out_file = log_path / f"game_{game_index:04d}.json"
        out_file.write_text(log.model_dump_json(indent=None), encoding="utf-8")

        return {
            "game_index": game_index,
            "total_hands": log.total_hands,
            "elapsed_sec": round(elapsed, 2),
            "rankings": log.final_rankings[:3],
        }
    except Exception as exc:
        # Re-raise with full traceback so the main process can capture it
        raise RuntimeError(
            f"Game {game_index} failed: {exc}\n{traceback.format_exc()}"
        ) from exc


# ── Orchestrator ─────────────────────────────────────────────────


class SimulationRunner:
    """Manages a multi-game simulation run with parallel workers."""

    def __init__(self, log_base_dir: str | Path = "logs") -> None:
        self.log_base_dir = Path(log_base_dir)
        self._lock = Lock()
        self._running = False
        self._cancelled = False
        self._session_id: str = ""
        self._games_completed: int = 0
        self._games_failed: int = 0
        self._total_games: int = 0
        self._start_time: float = 0.0
        self._elapsed_final: float = 0.0
        self._futures: list[Future] = []
        self._pool: ProcessPoolExecutor | None = None
        self._errors: list[str] = []

    @property
    def status(self) -> dict[str, Any]:
        """Current simulation status."""
        if self._running:
            elapsed = time.monotonic() - self._start_time
        else:
            elapsed = self._elapsed_final
        return {
            "running": self._running,
            "cancelled": self._cancelled,
            "session_id": self._session_id,
            "games_completed": self._games_completed,
            "games_failed": self._games_failed,
            "total_games": self._total_games,
            "elapsed_sec": round(elapsed, 1),
            "progress_pct": round(
                self._games_completed / max(self._total_games, 1) * 100, 1
            ),
            "errors": self._errors[-5:],  # Last 5 errors
        }

    def start(self, config: SimConfig) -> str:
        """Start simulation in background threads. Returns session_id."""
        if self._running:
            raise RuntimeError("Simulation already running")

        self._session_id = f"sim_{datetime.now(tz=timezone.utc):%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
        self._total_games = config.num_games
        self._games_completed = 0
        self._games_failed = 0
        self._cancelled = False
        self._running = True
        self._start_time = time.monotonic()
        self._elapsed_final = 0.0
        self._errors = []

        log_dir = str(self.log_base_dir / self._session_id)

        # Serialize config for pickling across processes
        config_dict = {
            "game_mode": config.game_mode,
            "bots": config.bots,
            "num_games": config.num_games,
            "num_workers": config.num_workers,
            "memory_limit_mb": config.memory_limit_mb,
            "starting_chips": config.starting_chips,
            "blind_levels": config.blind_levels,
            "blind_up_hands": config.blind_up_hands,
            "small_blind": config.small_blind,
            "big_blind": config.big_blind,
            "buy_in_stack": config.buy_in_stack,
            "total_bankroll": config.total_bankroll,
            "num_hands": config.num_hands,
            "auto_rebuy": config.auto_rebuy,
            "rake_pct": config.rake_pct,
        }

        try:
            self._pool = ProcessPoolExecutor(max_workers=config.num_workers)
        except Exception as exc:
            logger.error("Failed to create process pool: %s", exc)
            self._running = False
            self._errors.append(f"Failed to create process pool: {exc}")
            raise

        self._futures = []

        for i in range(config.num_games):
            future = self._pool.submit(_run_single_game, config_dict, i, log_dir)
            future.add_done_callback(self._on_game_done)
            self._futures.append(future)

        return self._session_id

    def stop(self) -> None:
        """Cancel the running simulation."""
        self._cancelled = True
        self._elapsed_final = time.monotonic() - self._start_time
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)
        self._running = False

    def _on_game_done(self, future: Future) -> None:
        """Callback when a single game completes or fails."""
        with self._lock:
            exc = future.exception()
            if exc is not None:
                self._games_failed += 1
                error_msg = str(exc)[:500]
                self._errors.append(error_msg)
                logger.error("Game failed: %s", error_msg)
            else:
                self._games_completed += 1

            total_done = self._games_completed + self._games_failed
            if total_done >= self._total_games:
                self._elapsed_final = time.monotonic() - self._start_time
                self._running = False
                if self._pool:
                    self._pool.shutdown(wait=False)


# ── Module-level singleton ───────────────────────────────────────

_runner: SimulationRunner | None = None


def get_runner(log_dir: str | Path = "logs") -> SimulationRunner:
    """Get or create the module-level simulation runner."""
    global _runner
    if _runner is None:
        _runner = SimulationRunner(log_base_dir=log_dir)
    return _runner
