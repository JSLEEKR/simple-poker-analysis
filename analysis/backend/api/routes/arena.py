"""Bot Arena API routes — run arena, get results & chart."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

router = APIRouter()

# ── Arena state (singleton) ──────────────────────────────────────

_arena_state: dict[str, Any] = {
    "running": False,
    "progress": 0,
    "total_sessions": 0,
    "completed_sessions": 0,
    "elapsed_sec": 0,
    "results": None,
    "error": None,
}
_arena_lock = threading.Lock()


class ArenaStartRequest(BaseModel):
    num_sessions: int = 5
    hands_per_session: int = 1000
    bot_types: list[str] | None = None
    include_probot: bool = False


def _run_arena_thread(req: ArenaStartRequest) -> None:
    """Run arena in background thread."""
    import random
    from backend.core.simulation.cash_game import CashGameRunner
    from backend.core.simulation.schemas import BotPlayerConfig, TournamentLog
    from backend.tests.bot_arena import ArenaAnalyzer, ARENA_BOT_TYPES

    global _arena_state

    bot_types = list(req.bot_types or ARENA_BOT_TYPES)
    if req.include_probot and "probot" not in bot_types:
        bot_types.append("probot")

    logs: list[TournamentLog] = []
    t0 = time.monotonic()

    try:
        for session_idx in range(req.num_sessions):
            with _arena_lock:
                if not _arena_state["running"]:
                    return  # cancelled

            shuffled = list(bot_types[:6])
            random.shuffle(shuffled)

            bot_configs = []
            for i, bt in enumerate(shuffled):
                bot_configs.append(BotPlayerConfig(
                    seat=i + 1,
                    player_name=f"Bot-{bt}-{i+1}",
                    bot_type=bt,
                ))

            runner = CashGameRunner(
                bots_config=bot_configs,
                small_blind=25,
                big_blind=50,
                buy_in_stack=10000,
                total_bankroll=200000,
                num_hands=req.hands_per_session,
                max_players=6,
                auto_rebuy=True,
                rake_pct=0.0,
            )

            log = runner.run()
            logs.append(log)

            elapsed = time.monotonic() - t0
            with _arena_lock:
                _arena_state["completed_sessions"] = session_idx + 1
                _arena_state["progress"] = int(
                    (session_idx + 1) / req.num_sessions * 100
                )
                _arena_state["elapsed_sec"] = round(elapsed, 1)

        # Analyze
        analyzer = ArenaAnalyzer(logs, big_blind=50)

        # Generate chart
        chart_dir = Path(__file__).parent.parent.parent / "tests"
        chart_path = chart_dir / "arena_profit_chart.png"
        try:
            analyzer.generate_chart(save_path=chart_path)
        except Exception:
            pass

        total_hands = sum(log.total_hands for log in logs)
        rankings = analyzer.rankings()
        hud = analyzer.hud_stats()
        vuln = analyzer.vulnerability_report()

        # Cumulative profit data for frontend chart
        data = analyzer._collect()
        cum_profit = data.get("cumulative_profit", {})
        # Convert to BB units, sample down if too many points
        chart_data: dict[str, list[float]] = {}
        big_blind = 50
        for bt, values in cum_profit.items():
            bb_vals = [v / big_blind for v in values]
            # Sample to max ~500 points for frontend performance
            if len(bb_vals) > 500:
                step = len(bb_vals) / 500
                sampled = [bb_vals[int(i * step)] for i in range(500)]
                sampled.append(bb_vals[-1])
                chart_data[bt] = [round(v, 1) for v in sampled]
            else:
                chart_data[bt] = [round(v, 1) for v in bb_vals]

        with _arena_lock:
            _arena_state["running"] = False
            _arena_state["progress"] = 100
            _arena_state["results"] = {
                "total_hands": total_hands,
                "num_sessions": req.num_sessions,
                "rankings": rankings,
                "hud_stats": hud,
                "vulnerability": vuln,
                "chart_data": chart_data,
            }

    except Exception as e:
        with _arena_lock:
            _arena_state["running"] = False
            _arena_state["error"] = str(e)


# ── Endpoints ────────────────────────────────────────────────────


@router.post("/start")
async def start_arena(req: ArenaStartRequest) -> dict[str, Any]:
    """Start a bot arena session."""
    global _arena_state

    with _arena_lock:
        if _arena_state["running"]:
            raise HTTPException(status_code=409, detail="Arena already running")
        _arena_state = {
            "running": True,
            "progress": 0,
            "total_sessions": req.num_sessions,
            "completed_sessions": 0,
            "elapsed_sec": 0,
            "results": None,
            "error": None,
        }

    thread = threading.Thread(target=_run_arena_thread, args=(req,), daemon=True)
    thread.start()

    return {"status": "started", "total_sessions": req.num_sessions}


@router.get("/status")
async def arena_status() -> dict[str, Any]:
    """Get arena run status."""
    with _arena_lock:
        return {
            "running": _arena_state["running"],
            "progress": _arena_state["progress"],
            "total_sessions": _arena_state["total_sessions"],
            "completed_sessions": _arena_state["completed_sessions"],
            "elapsed_sec": _arena_state["elapsed_sec"],
            "has_results": _arena_state["results"] is not None,
            "error": _arena_state["error"],
        }


@router.get("/results")
async def arena_results() -> dict[str, Any]:
    """Get arena results."""
    with _arena_lock:
        if _arena_state["results"] is None:
            raise HTTPException(status_code=404, detail="No arena results available")
        return _arena_state["results"]


@router.post("/stop")
async def stop_arena() -> dict[str, str]:
    """Stop running arena."""
    with _arena_lock:
        if not _arena_state["running"]:
            raise HTTPException(status_code=409, detail="No arena running")
        _arena_state["running"] = False
    return {"status": "stopped"}


@router.get("/chart")
async def arena_chart() -> FileResponse:
    """Serve the arena profit chart PNG."""
    chart_path = Path(__file__).parent.parent.parent / "tests" / "arena_profit_chart.png"
    if not chart_path.exists():
        raise HTTPException(status_code=404, detail="No chart available")
    return FileResponse(str(chart_path), media_type="image/png")
