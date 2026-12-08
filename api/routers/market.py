"""Market K-line bars, pluggable strategies, and A-Share backtest endpoints (`/api/market/*`)."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import get_market_adapter
from api.schemas import BacktestRunRequest
from core.backtest.engine import AShareBacktestEngine, BacktestConfig
from core.data.base import BaseMarketAdapter, DataFetchError
from core.strategy.base import StrategyRegistry

router = APIRouter(prefix="/api/market", tags=["market"])


@router.get("/strategies")
def list_registered_strategies() -> dict[str, Any]:
    """Return auto-discovered pluggable strategies and their UI parameter schemas."""
    items = StrategyRegistry.list_strategies()
    return {"count": len(items), "strategies": items}


@router.get("/bars/{symbol}")
def get_kline_bars(
    symbol: str,
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    adjust: Literal["qfq", "hfq", "none"] = Query(default="qfq"),
    strategy_id: str | None = Query(default=None, description="可选叠加策略买卖信号"),
    adapter: BaseMarketAdapter = Depends(get_market_adapter),
) -> dict[str, Any]:
    try:
        clean_symbol = adapter.normalize_symbol(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    end_iso = end_date or dt.date.today().strftime("%Y-%m-%d")
    start_iso = start_date or (dt.date.today() - dt.timedelta(days=180)).strftime("%Y-%m-%d")

    try:
        df = adapter.get_daily_bars(
            clean_symbol, start_date=start_iso, end_date=end_iso, adjust=adjust
        )
    except (ValueError, DataFetchError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not df.empty:
        df = df.copy()
        for win in (5, 10, 20, 60):
            df[f"ma{win}"] = df["close"].rolling(win, min_periods=1).mean().round(3)
        if strategy_id:
            try:
                strat = StrategyRegistry.create(strategy_id)
                df = strat.generate_signals(df)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    clean_records = df.where(df.notna(), None).to_dict(orient="records") if not df.empty else []
    return {
        "symbol": clean_symbol,
        "adjust": adjust,
        "count": len(clean_records),
        "bars": clean_records,
    }


@router.post("/backtest")
def run_strategy_backtest(
    req: BacktestRunRequest,
    adapter: BaseMarketAdapter = Depends(get_market_adapter),
) -> dict[str, Any]:
    try:
        clean_symbol = adapter.normalize_symbol(req.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        strategy = StrategyRegistry.create(req.strategy_id, params=req.strategy_params)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    end_iso = req.end_date or dt.date.today().strftime("%Y-%m-%d")
    try:
        df = adapter.get_daily_bars(
            clean_symbol, start_date=req.start_date, end_date=end_iso, adjust="qfq"
        )
    except (ValueError, DataFetchError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if df.empty:
        raise HTTPException(status_code=404, detail=f"区间 {req.start_date}~{end_iso} 无行情数据")

    bm_df = None
    if req.include_benchmark:
        try:
            bm_df = adapter.get_index_daily_bars(
                "000300", start_date=req.start_date, end_date=end_iso
            )
        except Exception:
            bm_df = None

    bt_cfg = BacktestConfig.from_yaml(
        overrides={
            "initial_cash": req.initial_cash,
            "position_pct": req.position_pct,
            "slippage_rate": req.slippage_rate,
            "execution_mode": req.execution_mode,
        }
    )
    engine = AShareBacktestEngine(config=bt_cfg)
    res = engine.run(
        df=df,
        strategy=strategy,
        symbol=clean_symbol,
        stock_name=req.stock_name,
        benchmark_df=bm_df,
    )

    sig_df = res.signals_df.copy()
    for win in (5, 10, 20):
        sig_df[f"ma{win}"] = sig_df["close"].rolling(win, min_periods=1).mean().round(3)

    return {
        "symbol": res.symbol,
        "strategy_id": strategy.strategy_id,
        "strategy_name": res.strategy_name,
        "metrics": res.metrics,
        "equity_curve": res.equity_curve.where(res.equity_curve.notna(), None).to_dict(
            orient="records"
        ),
        "trades": res.trades.to_dict(orient="records") if not res.trades.empty else [],
        "rejected_orders": (
            res.rejected_orders.to_dict(orient="records") if not res.rejected_orders.empty else []
        ),
        "signals_bars": sig_df.where(sig_df.notna(), None).to_dict(orient="records"),
    }
