"""Phase 2 unit & integration tests: Pluggable StrategyRegistry & Native A-Share Backtest Engine."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.backtest.engine import AShareBacktestEngine, BacktestConfig
from core.data.cn_ashare import AShareAdapter
from core.strategy.base import BaseStrategy, ParamSpec, StrategyRegistry


def _make_bars(rows: list[tuple[str, float, float, float, float, int, int]]) -> pd.DataFrame:
    """Helper for unit-test deterministic price/signal sequences."""
    data = []
    for item in rows:
        d, o, h, l, c, sig, post_sig = item
        data.append(
            {
                "date": d,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": 1_000_000.0,
                "amount": 10_000_000.0,
                "pct_chg": 0.0,
                "turnover": 1.5,
                "signal": sig,
                "intraday_after_buy_signal": post_sig,
                "signal_reason": "单元测试信号",
            }
        )
    return pd.DataFrame(data)


def test_strategy_registry_auto_discovery_and_dynamic_plugin() -> None:
    """Verify built-in strategies auto-discover and new subclasses self-register without UI changes."""
    items = StrategyRegistry.list_strategies()
    ids = {it["strategy_id"] for it in items}
    assert "ma_trend" in ids
    assert "volume_breakout" in ids

    ma_strat = StrategyRegistry.create("ma_trend", params={"fast_window": 10, "slow_window": 30})
    assert ma_strat.params["fast_window"] == 10
    assert ma_strat.params["slow_window"] == 30

    # Define a new plug-in strategy dynamically and verify instant registration
    class CustomTestPluginStrategy(BaseStrategy):
        strategy_id = "_unit_test_custom"
        name = "动态插件测试策略"
        description = "验证零代码改动注册"
        params_schema = [ParamSpec("threshold", "阈值", "float", 1.5)]

        def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
            out = df.copy()
            out["signal"] = 0
            out["signal_reason"] = ""
            out["score"] = 0.0
            return out

    try:
        inst = StrategyRegistry.create("_unit_test_custom")
        assert inst.params["threshold"] == 1.5
    finally:
        StrategyRegistry._strategies.pop("_unit_test_custom", None)


def test_lot_rounding_min_commission_and_stamp_duty_exact_math() -> None:
    """Verify 100-share lot rounding, 5 RMB min commission, 0.025% rate, and 0.05% sell-only stamp duty."""
    # 1. Small account: 5580 RMB, buy @ 12.50 (446 shares raw -> must round down to 400 shares = 5000 RMB)
    cfg = BacktestConfig(
        initial_cash=5580.0,
        slippage_rate=0.0,
        commission_rate=0.00025,
        min_commission=5.0,
        stamp_duty_rate=0.0005,
        execution_mode="same_close",
    )
    engine = AShareBacktestEngine(cfg)
    df = _make_bars(
        [
            ("2026-11-02", 12.50, 12.60, 12.40, 12.50, 1, 0),   # Buy 400 @ 12.50 = 5000, fee=5.00 (min)
            ("2026-11-03", 13.80, 14.10, 13.70, 14.00, -1, 0),  # Sell 400 @ 14.00 = 5600, fee=5.00 + stamp=2.80
        ]
    )
    res = engine.run(df, symbol="600000")
    assert len(res.trades) == 2

    buy_tx = res.trades.iloc[0]
    assert buy_tx["shares"] == 400
    assert buy_tx["shares"] % 100 == 0
    assert buy_tx["gross_amount"] == 5000.00
    assert buy_tx["commission"] == 5.00  # 5000 * 0.00025 = 1.25 -> floored at 5.00 RMB
    assert buy_tx["stamp_duty"] == 0.00  # No stamp duty on BUY

    sell_tx = res.trades.iloc[1]
    assert sell_tx["shares"] == 400
    assert sell_tx["gross_amount"] == 5600.00
    assert sell_tx["commission"] == 5.00
    assert sell_tx["stamp_duty"] == 2.80  # 5600 * 0.0005 = 2.80 RMB
    assert sell_tx["realized_pnl"] == pytest.approx(587.20, abs=1e-2)
    assert res.metrics["final_equity"] == pytest.approx(6167.20, abs=1e-2)

    # 2. Larger account: 100,000 RMB -> proportional commission > 5.00 RMB
    comm_large, stamp_buy = engine.calc_buy_fees(80_000.0)
    assert comm_large == 20.00  # 80,000 * 0.00025 = 20.00
    assert stamp_buy == 0.00
    comm_sell, stamp_sell = engine.calc_sell_fees(80_000.0)
    assert comm_sell == 20.00
    assert stamp_sell == 40.00  # 80,000 * 0.0005 = 40.00


def test_t_plus_one_settlement_strictly_blocks_same_day_sell() -> None:
    """Verify shares bought on Day T cannot be sold on Day T, and unlock on Day T+1."""
    cfg = BacktestConfig(initial_cash=50_000.0, slippage_rate=0.0, execution_mode="same_close")
    engine = AShareBacktestEngine(cfg)
    df = _make_bars(
        [
            # Day 1: Buy signal (1) AND immediate same-day sell attempt (-1)
            ("2026-11-02", 20.0, 20.5, 19.8, 20.0, 1, -1),
            # Day 2: Sell signal (-1) on T+1 -> should succeed now!
            ("2026-11-03", 20.2, 21.0, 20.0, 20.8, -1, 0),
        ]
    )
    res = engine.run(df, symbol="000001")

    # Verify same-day sell was rejected by T+1 rule
    assert not res.rejected_orders.empty
    assert res.rejected_orders.iloc[0]["code"] == "REJECTED_T_PLUS_1"
    assert res.rejected_orders.iloc[0]["date"] == "2026-11-02"

    # End of Day 1: shares held in locked_shares, available_shares == 0
    assert res.equity_curve.iloc[0]["locked_shares"] == 2400
    assert res.equity_curve.iloc[0]["available_shares"] == 0

    # Day 2: T+1 unlocked and sold cleanly
    assert len(res.trades) == 2
    assert res.trades.iloc[1]["action"] == "SELL"
    assert res.trades.iloc[1]["date"] == "2026-11-03"
    assert res.equity_curve.iloc[1]["shares"] == 0


def test_price_limits_main_board_10pct_vs_growth_20pct_and_deferred_limit_down() -> None:
    """Verify 10% main-board vs 20% ChiNext/STAR price limits, limit-up block, and limit-down deferral."""
    cfg = BacktestConfig(initial_cash=50_000.0, slippage_rate=0.0, execution_mode="next_open")
    engine = AShareBacktestEngine(cfg)

    # Scenario A: Main board (600519, 10% limit) -> prev close 10.00, next open 11.00 (limit-up) -> REJECTED
    df_main = _make_bars(
        [
            ("2026-11-02", 9.80, 10.00, 9.70, 10.00, 1, 0),   # Signal BUY queued for 11-03 open
            ("2026-11-03", 11.00, 11.00, 11.00, 11.00, 0, 0), # One-word 10% limit up -> cannot buy!
        ]
    )
    res_main = engine.run(df_main, symbol="600519")
    assert res_main.trades.empty
    assert res_main.rejected_orders.iloc[0]["code"] == "REJECTED_LIMIT_UP"

    # Scenario B: ChiNext/STAR (300750, 20% limit) -> +11% open (11.10) is NOT limit-up (limit is 12.00) -> FILLED!
    res_growth = engine.run(
        _make_bars(
            [
                ("2026-11-02", 9.80, 10.00, 9.70, 10.00, 1, 0),
                ("2026-11-03", 11.10, 11.50, 11.00, 11.30, 0, 0),
            ]
        ),
        symbol="300750",
    )
    assert len(res_growth.trades) == 1
    assert res_growth.trades.iloc[0]["action"] == "BUY"

    # Scenario C: Limit-down sell blocked on Day 3 (9.00 on 10.00 prev close), deferred & sold on Day 4 open!
    df_limit_down = _make_bars(
        [
            ("2026-11-02", 10.00, 10.20, 9.90, 10.00, 1, 0),   # Queue BUY
            ("2026-11-03", 10.00, 10.10, 9.95, 10.00, -1, 0),  # Filled BUY @ 10.00, close signal SELL queued
            ("2026-11-04", 9.00, 9.00, 9.00, 9.00, 0, 0),      # One-word 10% limit down @ 9.00 -> cannot sell!
            ("2026-11-05", 8.60, 8.90, 8.50, 8.80, 0, 0),      # Limit-down opens @ 8.60 -> deferred sell executes!
        ]
    )
    res_ld = engine.run(df_limit_down, symbol="600036")
    assert len(res_ld.rejected_orders) == 1
    assert res_ld.rejected_orders.iloc[0]["code"] == "REJECTED_LIMIT_DOWN"
    assert res_ld.rejected_orders.iloc[0]["date"] == "2026-11-04"
    assert len(res_ld.trades) == 2
    assert res_ld.trades.iloc[1]["date"] == "2026-11-05"
    assert res_ld.trades.iloc[1]["price"] == 8.60


def run_live_backtest_acceptance() -> None:
    """Run real historical A-Share backtest on 300750 & 600519 vs CSI 300 benchmark."""
    print("=" * 78)
    print("AlphaGuard Phase 2 真实验收：插件策略自动发现 + A 股原生回测 (对比沪深300基准)")
    print("=" * 78)
    strategies = StrategyRegistry.list_strategies()
    print(f"已自动发现策略插件 ({len(strategies)} 个): {[s['strategy_id'] + ':' + s['name'] for s in strategies]}")

    adapter = AShareAdapter()
    bm_df = adapter.get_index_daily_bars("000300", start_date="2026-01-01", end_date="2026-12-08")

    for sym, name, strat_id in [
        ("300750", "宁德时代(创业板20%涨跌停)", "ma_trend"),
        ("600519", "贵州茅台(主板10%涨跌停)", "volume_breakout"),
    ]:
        df = adapter.get_daily_bars(sym, start_date="2026-01-01", end_date="2026-12-08", adjust="qfq")
        strat = StrategyRegistry.create(strat_id)
        engine = AShareBacktestEngine()
        res = engine.run(df, strategy=strat, symbol=sym, stock_name=name, benchmark_df=bm_df)

        print(f"\n>>> 标的: {sym} {name} | 策略: {res.strategy_name} ({strat_id})")
        print(f"  回测区间: {df['date'].iloc[0]} ~ {df['date'].iloc[-1]} (共 {len(df)} 个交易日)")
        m = res.metrics
        print(
            f"  初始资金: {m['initial_cash']:,.2f} | 期末净资产: {m['final_equity']:,.2f} | "
            f"总收益率: {m['total_return_pct']}% | 年化: {m['annualized_return_pct']}%"
        )
        print(
            f"  沪深300同期: {m['benchmark_return_pct']}% | 超额收益: {m['excess_return_pct']}% | "
            f"最大回撤: {m['max_drawdown_pct']}% | 夏普: {m['sharpe_ratio']}"
        )
        print(
            f"  完整平仓回合: {m['total_round_trips']} 次 | 胜率: {m['win_rate_pct']}% | "
            f"盈亏比: {m['profit_loss_ratio']} | 累计摩擦成本(佣金+印花税): {m['total_fees']} 元"
        )
        if not res.trades.empty:
            print("  最近 4 笔真实撮合交易明细:")
            cols = ["date", "action", "price", "shares", "commission", "stamp_duty", "realized_pnl", "reason"]
            print(res.trades[cols].tail(4).to_string(index=False))
    print("=" * 78)


if __name__ == "__main__":
    run_live_backtest_acceptance()
