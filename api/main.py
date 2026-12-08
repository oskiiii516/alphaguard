"""AlphaGuard FastAPI Main Entrypoint (`api/main.py`).

Run locally with:
    uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.auth import is_auth_enabled, verify_app_token
from api.routers import discipline, market, radar, system


def create_app() -> FastAPI:
    application = FastAPI(
        title="AlphaGuard Quantitative & Discipline API",
        description="A 股量化复盘、上班族纪律风控哨兵与 AI 排雷后端服务",
        version="1.0.0",
    )

    # Enable CORS for React Web & Capacitor Android/iOS WebView origins
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*", "X-App-Token", "Content-Type"],
    )

    @application.get("/api/health", tags=["health"])
    def health_check() -> dict[str, Any]:
        """Public health probe (allows mobile App to check server reachability & token requirement)."""
        return {
            "status": "ok",
            "service": "alphaguard-api",
            "version": "1.0.0",
            "auth_required": is_auth_enabled(),
        }

    auth_dep = [Depends(verify_app_token)]
    application.include_router(discipline.router, dependencies=auth_dep)
    application.include_router(radar.router, dependencies=auth_dep)
    application.include_router(market.router, dependencies=auth_dep)
    application.include_router(system.router, dependencies=auth_dep)

    return application


app = create_app()
