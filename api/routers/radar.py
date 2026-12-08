"""Hard Indicator Screener & AI Risk Radar endpoints (`/api/radar/*`)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import get_hard_screener, get_market_adapter, get_radar_analyzer
from api.schemas import RadarAnalyzeRequest, RadarScreenRequest
from core.ai_radar.analyzer import AIRadarAnalyzer, HardScreener
from core.data.base import BaseMarketAdapter
from core.strategy.base import StrategyRegistry

router = APIRouter(prefix="/api/radar", tags=["radar"])


@router.post("/screen")
def run_hard_screener(
    req: RadarScreenRequest,
    screener: HardScreener = Depends(get_hard_screener),
    analyzer: AIRadarAnalyzer = Depends(get_radar_analyzer),
) -> dict[str, Any]:
    try:
        strategy = StrategyRegistry.create(req.strategy_id, params=req.strategy_params)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    candidates = screener.screen(
        strategy=strategy,
        top_n=req.top_n,
        custom_symbols=req.custom_symbols,
        min_daily_amount=req.min_daily_amount,
        require_buy_signal=req.require_buy_signal,
    )

    items: list[dict[str, Any]] = []
    for c in candidates:
        entry = asdict(c)
        if req.auto_analyze:
            rep = analyzer.analyze_stock(
                symbol=c.symbol,
                name=c.name,
                scan_date=c.date,
                latest_price=c.close,
                pct_chg=c.pct_chg,
                turnover=c.turnover,
                strategy_reason=c.signal_reason,
            )
            entry["radar"] = {
                "risk_level": rep.risk_level,
                "risk_light": rep.risk_light,
                "risk_flags": rep.risk_flags,
                "catalyst_summary": rep.catalyst_summary,
                "discipline_suggestion": rep.discipline_suggestion,
                "cache_hit": rep.cache_hit,
                "model_name": rep.model_name,
            }
        items.append(entry)

    return {
        "strategy_id": strategy.strategy_id,
        "strategy_name": strategy.name,
        "count": len(items),
        "candidates": items,
    }


@router.post("/analyze/{symbol}")
def analyze_single_stock(
    symbol: str,
    req: RadarAnalyzeRequest,
    adapter: BaseMarketAdapter = Depends(get_market_adapter),
    analyzer: AIRadarAnalyzer = Depends(get_radar_analyzer),
) -> dict[str, Any]:
    try:
        clean_symbol = adapter.normalize_symbol(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    rep = analyzer.analyze_stock(
        symbol=clean_symbol,
        name=req.name,
        scan_date=req.scan_date,
        latest_price=req.latest_price,
        pct_chg=req.pct_chg,
        turnover=req.turnover,
        strategy_reason=req.strategy_reason,
        force_refresh=req.force_refresh,
    )
    return {
        "scan_date": rep.scan_date,
        "symbol": rep.symbol,
        "name": rep.name,
        "risk_level": rep.risk_level,
        "risk_light": rep.risk_light,
        "risk_flags": rep.risk_flags,
        "catalyst_summary": rep.catalyst_summary,
        "discipline_suggestion": rep.discipline_suggestion,
        "model_name": rep.model_name,
        "cache_hit": rep.cache_hit,
        "warnings": rep.warnings,
    }


@router.get("/history")
def list_radar_history(
    limit: int = Query(default=20, ge=1, le=100),
    analyzer: AIRadarAnalyzer = Depends(get_radar_analyzer),
) -> dict[str, Any]:
    df = analyzer.list_recent_reports(limit=limit)
    return {"count": len(df), "reports": df.to_dict(orient="records")}
