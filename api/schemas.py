"""Pydantic request and response schemas for AlphaGuard REST API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class TakeProfitTierModel(BaseModel):
    profit_pct: float = Field(..., gt=0, description="触发止盈收益率(%)")
    sell_ratio: float = Field(..., gt=0, le=1.0, description="减仓比例(0~1)")
    label: str = ""


class PositionUpsertRequest(BaseModel):
    symbol: str = Field(..., min_length=6, description="股票代码，如 600519")
    name: str = ""
    pool_type: Literal["HOLDING", "WATCHLIST"] = "HOLDING"
    template_id: str | None = Field(
        default=None,
        description="可选一键纪律模板ID: trend_pullback | bottom_breakout | theme_ma5_defense",
    )
    cost_price: float = Field(default=0.0, ge=0.0)
    shares: int = Field(default=0, ge=0)
    buy_date: str = ""
    buy_logic: str | None = None
    expected_holding_period: str | None = None
    max_position_pct: float | None = None
    hard_stop_loss_pct: float | None = None
    hard_stop_loss_price: float | None = None
    ma_defense_period: int | None = None
    take_profit_tiers: list[TakeProfitTierModel] | None = None
    trailing_drawdown_pct: float | None = None
    trailing_min_profit_pct: float | None = None
    notes: str | None = None


class PatrolRunRequest(BaseModel):
    pool_type: Literal["HOLDING", "WATCHLIST", "ALL"] = "ALL"
    as_of_date: str | None = None
    push_notify: bool = False
    dry_run: bool = True
    force_push: bool = False


class IntradayCheckRequest(BaseModel):
    force_outside_hours: bool = True
    push_notify: bool = False
    dry_run: bool = True


class RadarScreenRequest(BaseModel):
    strategy_id: str = "ma_trend"
    strategy_params: dict[str, Any] = Field(default_factory=dict)
    top_n: int = Field(default=5, ge=1, le=20)
    custom_symbols: list[str] | None = None
    min_daily_amount: float | None = None
    require_buy_signal: bool = True
    auto_analyze: bool = False


class RadarAnalyzeRequest(BaseModel):
    name: str = ""
    scan_date: str | None = None
    latest_price: float = 0.0
    pct_chg: float = 0.0
    turnover: float = 0.0
    strategy_reason: str = ""
    force_refresh: bool = False


class BacktestRunRequest(BaseModel):
    symbol: str = Field(..., min_length=6)
    stock_name: str = ""
    strategy_id: str = "ma_trend"
    strategy_params: dict[str, Any] = Field(default_factory=dict)
    start_date: str = "2026-01-01"
    end_date: str | None = None
    initial_cash: float = Field(default=200_000.0, gt=1000.0)
    position_pct: float = Field(default=1.0, gt=0.05, le=1.0)
    slippage_rate: float = Field(default=0.0005, ge=0.0, le=0.05)
    execution_mode: Literal["next_open", "same_close"] = "next_open"
    include_benchmark: bool = True


class SyncDataRequest(BaseModel):
    symbols: list[str] = Field(default_factory=lambda: ["600519", "300750"])
    start_date: str | None = None
    end_date: str | None = None
    refresh_universe: bool = False


class TestPushRequest(BaseModel):
    title: str = "🔔 AlphaGuard 手机推送通道连通性测试"
    message: str = "## ✅ 推送连通正常\n- 你的纪律执行官与盘中哨兵已就绪，触及红线将第一时间提醒！"
    dry_run: bool = False


class WatcherToggleRequest(BaseModel):
    enable: bool = True
