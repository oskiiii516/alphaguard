"""System health, SQLite cache status, data sync, push connectivity, and watcher toggle (`/api/system/*`)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends

from api.auth import is_auth_enabled
from api.deps import (
    get_intraday_watcher,
    get_market_adapter,
    get_push_notifier,
    get_radar_analyzer,
    get_storage,
)
from api.schemas import SyncDataRequest, TestPushRequest, WatcherToggleRequest
from core.ai_radar.analyzer import AIRadarAnalyzer
from core.data.base import BaseMarketAdapter
from core.data.storage import LocalStorage
from core.discipline.intraday_watcher import IntradayWatcher
from core.notifier.push import PushNotifier

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/status")
def get_system_status(
    storage: LocalStorage = Depends(get_storage),
    notifier: PushNotifier = Depends(get_push_notifier),
    analyzer: AIRadarAnalyzer = Depends(get_radar_analyzer),
    watcher: IntradayWatcher = Depends(get_intraday_watcher),
) -> dict[str, Any]:
    return {
        "auth_enabled": is_auth_enabled(),
        "cache": storage.get_cache_stats(),
        "push_channels": notifier.configured_channels(),
        "llm": {
            "configured": analyzer.has_valid_llm_key(),
            "base_url": analyzer.base_url,
            "model_name": analyzer.model_name,
        },
        "intraday_watcher": watcher.status_dict(),
    }


@router.post("/sync")
def trigger_incremental_sync(
    req: SyncDataRequest,
    adapter: BaseMarketAdapter = Depends(get_market_adapter),
) -> dict[str, Any]:
    end_iso = req.end_date or dt.date.today().strftime("%Y-%m-%d")
    start_iso = req.start_date or (dt.date.today() - dt.timedelta(days=180)).strftime("%Y-%m-%d")

    universe_count = 0
    if req.refresh_universe:
        uni_df = adapter.get_stock_list(force_refresh=True)
        universe_count = len(uni_df)

    synced: list[dict[str, Any]] = []
    for sym in req.symbols:
        code = adapter.normalize_symbol(sym)
        df = adapter.get_daily_bars(code, start_date=start_iso, end_date=end_iso, adjust="qfq")
        meta = getattr(adapter, "last_fetch_meta", {})
        synced.append({"symbol": code, "rows": len(df), "meta": meta})

    return {
        "universe_refreshed_count": universe_count,
        "synced_symbols": synced,
    }


@router.post("/test-push")
def test_push_connectivity(
    req: TestPushRequest,
    notifier: PushNotifier = Depends(get_push_notifier),
) -> dict[str, Any]:
    res = notifier.send_markdown(
        title=req.title,
        markdown_body=req.message,
        dry_run=req.dry_run,
        print_preview=False,
    )
    return {
        "ok": res.ok,
        "dry_run": res.dry_run,
        "channels_attempted": res.channels_attempted,
        "channels_succeeded": res.channels_succeeded,
        "errors": res.errors,
        "markdown_preview": res.markdown_body,
    }


@router.post("/watcher/toggle")
def toggle_intraday_watcher(
    req: WatcherToggleRequest,
    watcher: IntradayWatcher = Depends(get_intraday_watcher),
) -> dict[str, Any]:
    if req.enable:
        watcher.start_background()
    else:
        watcher.stop_background()
    return watcher.status_dict()
