"""Statistics API routes.

Read-only endpoints for viewing aggregated simulation statistics.
Mirrors the structure from the main poker project but without auth.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time as _time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.config import LOG_DIR
from backend.core.analysis.stats_aggregator import StatsAggregator
from backend.core.simulation.schemas import (
    BotPlayerConfig,
    GameConfig,
    HandActionLog,
    HandLog,
    HandPlayerSnapshot,
    TournamentLog,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# TTL-based caches
_CACHE_TTL = 60
_stats_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_logs_cache: dict[str, tuple[float, list[TournamentLog]]] = {}

_setattr = object.__setattr__
_EMPTY_SET: frozenset[str] = frozenset()


def _bare(cls: type, d: dict) -> Any:
    """Ultra-fast model construction — sets __dict__ directly."""
    obj = cls.__new__(cls)
    _setattr(obj, "__dict__", d)
    _setattr(obj, "__pydantic_fields_set__", _EMPTY_SET)
    _setattr(obj, "__pydantic_extra__", None)
    return obj


def _fast_construct_log(data: dict) -> TournamentLog:
    """Construct TournamentLog by setting __dict__ directly."""
    cfg = data.get("config") or {}
    for b in cfg.get("bots", []):
        b.setdefault("name", b.get("player_name", ""))
    cfg["bots"] = [_bare(BotPlayerConfig, b) for b in cfg.get("bots", [])]
    # Compat aliases for stats_aggregator (expects different schema)
    cfg.setdefault("buy_in", cfg.get("starting_chips", 10000))
    cfg.setdefault("reentry_enabled", cfg.get("auto_rebuy", False))
    cfg.setdefault("money_positions", 3)
    cfg.setdefault("rake_pct", 0.0)
    data["config"] = _bare(GameConfig, cfg)

    raw_hands = data.get("hands") or []
    for h in raw_hands:
        h.setdefault("rake_collected", 0)
        for p in h.get("players", []):
            p.setdefault("name", p.get("player_name", ""))
            p.setdefault("hand_rank_name", "")
            p.setdefault("entry_count", 1)
        h["players"] = [_bare(HandPlayerSnapshot, p) for p in h.get("players", [])]
        for a in h.get("actions", []):
            a.setdefault("pot_at_time", a.get("pot_before", 0))
            a.setdefault("stack_at_time", a.get("stack_before", 0))
        h["actions"] = [_bare(HandActionLog, a) for a in h.get("actions", [])]
    data["hands"] = [_bare(HandLog, h) for h in raw_hands]

    sa = data.get("started_at", "")
    if isinstance(sa, str):
        try:
            data["started_at"] = datetime.fromisoformat(sa)
        except (ValueError, TypeError):
            data["started_at"] = datetime.now(tz=timezone.utc)
    fa = data.get("finished_at")
    if isinstance(fa, str):
        try:
            data["finished_at"] = datetime.fromisoformat(fa)
        except (ValueError, TypeError):
            data["finished_at"] = None

    data.setdefault("test_id", "")
    data.setdefault("total_entries", len(cfg.get("bots", [])))
    data.setdefault("total_rake", 0)
    data.setdefault("total_prize_pool", 0)
    data.setdefault("per_player_entries", {})
    return _bare(TournamentLog, data)


def _read_and_construct(path: Path) -> TournamentLog | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return _fast_construct_log(data)
    except Exception:
        logger.warning("Failed to read log: %s", path)
        return None


# ── Session scanning ─────────────────────────────────────────────


def _scan_sessions() -> list[dict[str, Any]]:
    """Scan logs directory for available sessions."""
    sessions: list[dict[str, Any]] = []
    if not LOG_DIR.exists():
        return sessions

    for d in LOG_DIR.iterdir():
        if not d.is_dir() or not d.name.startswith("sim_"):
            continue
        game_files = sorted(d.glob("game_*.json"))
        if not game_files:
            continue

        try:
            ts_str = d.name[4:19]  # sim_YYYYMMDD_HHMMSS_...
            created = datetime.strptime(ts_str, "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc)
        except ValueError:
            created = datetime.fromtimestamp(d.stat().st_mtime, tz=timezone.utc)

        total_hands = 0
        bot_types: set[str] = set()
        game_mode = "tournament"
        try:
            first = json.loads(game_files[0].read_text(encoding="utf-8"))
            for bc in first.get("config", {}).get("bots", []):
                bt = bc.get("bot_type", "unknown")
                bot_types.add(bt)
            total_hands = first.get("total_hands", 0) * len(game_files)
            game_mode = first.get("config", {}).get("game_mode", "tournament")
        except Exception:
            pass

        sessions.append({
            "session_id": d.name,
            "game_count": len(game_files),
            "total_hands": total_hands,
            "created_at": created.isoformat(),
            "bot_types": sorted(bot_types),
            "game_mode": game_mode,
        })

    sessions.sort(key=lambda s: s["created_at"], reverse=True)
    return sessions


def _load_session_logs(session_id: str) -> list[TournamentLog]:
    now = _time.monotonic()
    if session_id in _logs_cache:
        ts, cached = _logs_cache[session_id]
        if now - ts < _CACHE_TTL:
            return cached

    sim_dir = LOG_DIR / session_id
    if not sim_dir.is_dir():
        return []

    game_files = sorted(sim_dir.glob("game_*.json"))
    if not game_files:
        return []

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_read_and_construct, game_files))
    logs = [r for r in results if r is not None]

    if logs:
        _logs_cache[session_id] = (now, logs)
    return logs


# ── Endpoints ────────────────────────────────────────────────────


def _compute_session_stats(session_id: str) -> dict[str, Any]:
    now = _time.monotonic()
    if session_id in _stats_cache:
        ts, cached = _stats_cache[session_id]
        if now - ts < _CACHE_TTL:
            return cached

    logs = _load_session_logs(session_id)
    if not logs:
        return {}

    log_session_map = [(session_id, i) for i in range(len(logs))]
    aggregator = StatsAggregator(logs, log_session_map=log_session_map)
    stats = aggregator.compute_all()
    _stats_cache[session_id] = (_time.monotonic(), stats)
    return stats


def _compute_all_stats() -> dict[str, Any]:
    cache_key = "__all__"
    now = _time.monotonic()
    if cache_key in _stats_cache:
        ts, cached = _stats_cache[cache_key]
        if now - ts < _CACHE_TTL:
            return cached

    all_logs: list[TournamentLog] = []
    log_session_map: list[tuple[str, int]] = []
    sessions = _scan_sessions()

    for sess in sessions:
        sid = sess["session_id"]
        logs = _load_session_logs(sid)
        for i in range(len(logs)):
            log_session_map.append((sid, i))
        all_logs.extend(logs)

    if not all_logs:
        return {}

    aggregator = StatsAggregator(all_logs, log_session_map=log_session_map)
    stats = aggregator.compute_all()
    stats.setdefault("session_info", {})["session_count"] = len(sessions)
    stats["session_info"]["game_count"] = len(all_logs)
    _stats_cache[cache_key] = (_time.monotonic(), stats)
    return stats


@router.get("/sessions")
async def list_sessions() -> list[dict[str, Any]]:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _scan_sessions)


@router.get("/sessions/{session_id}")
async def get_session_stats(session_id: str) -> dict[str, Any]:
    loop = asyncio.get_event_loop()
    stats = await loop.run_in_executor(None, _compute_session_stats, session_id)
    if not stats:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return stats


@router.get("/all-sessions")
async def get_all_sessions_stats() -> dict[str, Any]:
    loop = asyncio.get_event_loop()
    stats = await loop.run_in_executor(None, _compute_all_stats)
    if not stats:
        raise HTTPException(status_code=404, detail="No logs found")
    return stats


def _get_game_hands_sync(session_id: str, game_index: int) -> dict[str, Any] | None:
    logs = _load_session_logs(session_id)
    if game_index < 0 or game_index >= len(logs):
        return None

    log = logs[game_index]
    hands_summary = []
    for h in log.hands:
        hands_summary.append({
            "hand_number": h.hand_number,
            "blind_level": h.blind_level,
            "small_blind": h.small_blind,
            "big_blind": h.big_blind,
            "pot_total": h.pot_total,
            "winners": h.winners,
            "community_cards": h.community_cards,
        })

    return {
        "game_index": game_index,
        "total_hands": log.total_hands,
        "final_rankings": log.final_rankings,
        "hands": hands_summary,
        "reentry_events": log.reentry_events,
    }


def _get_hand_replay_sync(
    session_id: str, game_index: int, hand_number: int,
) -> dict[str, Any] | None:
    logs = _load_session_logs(session_id)
    if game_index < 0 or game_index >= len(logs):
        return None

    log = logs[game_index]
    for h in log.hands:
        if h.hand_number == hand_number:
            return {
                "hand_number": h.hand_number,
                "dealer_seat": h.dealer_seat,
                "small_blind": h.small_blind,
                "big_blind": h.big_blind,
                "blind_level": h.blind_level,
                "community_cards": h.community_cards,
                "pot_total": h.pot_total,
                "players": [p.model_dump() for p in h.players],
                "actions": [a.model_dump() for a in h.actions],
                "winners": h.winners,
            }
    return None


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str) -> dict[str, str]:
    """Delete a simulation session and all its log files."""
    sim_dir = LOG_DIR / session_id
    if not sim_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    try:
        shutil.rmtree(sim_dir)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to delete: {e}")
    # Purge caches
    _stats_cache.pop(session_id, None)
    _stats_cache.pop("__all__", None)
    _logs_cache.pop(session_id, None)
    return {"status": "deleted", "session_id": session_id}


@router.get("/sessions/{session_id}/games/{game_index}/hands")
async def get_game_hands(session_id: str, game_index: int) -> dict[str, Any]:
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, _get_game_hands_sync, session_id, game_index)
    if result is None:
        raise HTTPException(status_code=404, detail="Game not found")
    return result


@router.get("/sessions/{session_id}/hands/{game_index}/{hand_number}")
async def get_hand_replay(
    session_id: str, game_index: int, hand_number: int,
) -> dict[str, Any]:
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, _get_hand_replay_sync, session_id, game_index, hand_number)
    if result is None:
        raise HTTPException(status_code=404, detail="Hand not found")
    return result
