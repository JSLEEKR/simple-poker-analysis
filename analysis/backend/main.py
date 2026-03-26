"""Poker Analysis — FastAPI application entry point."""

from __future__ import annotations

import re
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response, JSONResponse

from backend.config import CORS_ORIGINS

app = FastAPI(title="Poker Analysis", version="0.1.0")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── CamelCase middleware (snake_case → camelCase in responses) ────

_SNAKE_RE = re.compile(r"_([a-z0-9])")


def _to_camel(s: str) -> str:
    return _SNAKE_RE.sub(lambda m: m.group(1).upper(), s)


def _convert_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {_to_camel(k): _convert_keys(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_convert_keys(item) for item in obj]
    return obj


class CamelCaseMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        if isinstance(response, JSONResponse):
            body = _convert_keys(response.body)
            return JSONResponse(content=body, status_code=response.status_code)
        if hasattr(response, "body"):
            import json
            try:
                raw = b""
                async for chunk in response.body_iterator:
                    if isinstance(chunk, bytes):
                        raw += chunk
                    else:
                        raw += chunk.encode("utf-8")
                data = json.loads(raw)
                converted = _convert_keys(data)
                return JSONResponse(
                    content=converted,
                    status_code=response.status_code,
                    headers=dict(response.headers),
                )
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass
        return response


app.add_middleware(CamelCaseMiddleware)


# ── Routes ───────────────────────────────────────────────────────

from backend.api.routes.simulation import router as simulation_router
from backend.api.routes.stats import router as stats_router

app.include_router(simulation_router, prefix="/api/simulation", tags=["simulation"])
app.include_router(stats_router, prefix="/api/stats", tags=["stats"])


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
