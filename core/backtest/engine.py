"""Native China A-Share backtesting engine (T+1, 100-share lots, price limits, commission & stamp duty)."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal

import numpy as np
import pandas as pd

from core.config_loader import load_config
from core.strategy.base import BaseStrategy


def round_price_ashare(value: float) -> float:
    """Round price to 2 decimal places using standard exchange ROUND_HALF_UP."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@dataclass
class BacktestConfig:
    """Configuration parameters for A-share backtest execution."""

    initial_cash: float = 200_000.0
    position_pct: float = 1.0  # Target capital allocation per entry (0.1 ~ 1.0)
    lot_size: int = 100
    t_plus_one: bool = True
    commission_rate: float = 0.00025  # 万分之 2.5 双向
    min_commission: float = 5.0  # 最低 5 元
    stamp_duty_rate: float = 0.0005  # 万分之 5 仅卖出收取
    slippage_rate: float = 0.0005  # 双边滑点
    limit_pct_main: float = 10.0  # 主板涨跌停 10%
    limit_pct_growth: float = 20.0  # 创业板/科创板涨跌停 20%
    limit_pct_bse: float = 30.0  # 北交所涨跌停 30%
    limit_pct_st: float = 5.0  # ST/*ST 涨跌停 5%
    execution_mode: Literal["next_open", "same_close"] = "next_open"

    @classmethod
    def from_yaml(cls, overrides: dict[str, Any] | None = None) -> BacktestConfig:
        raw = load_config().get("backtest", {})
        kwargs: dict[str, Any] = {
            "initial_cash": float(raw.get("initial_cash", 200_000.0)),
            "lot_size": int(raw.get("lot_size", 100)),
            "t_plus_one": bool(raw.get("t_plus_one", True)),
            "commission_rate": float(raw.get("commission_rate", 0.00025)),
            "min_commission": float(raw.get("min_commission", 5.0)),
            "stamp_duty_rate": float(raw.get("stamp_duty_rate", 0.0005)),
            "slippage_rate": float(raw.get("slippage_rate", 0.0005)),
            "limit_pct_main": float(raw.get("limit_pct_main", 10.0)),
            "limit_pct_growth": float(raw.get("limit_pct_growth", 20.0)),
        }
        if overrides:
            kwargs.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**kwargs)


@dataclass
class BacktestResult:
    """Structured backtest output ready for CLI reporting and Streamlit Plotly rendering."""

    symbol: str
    strategy_name: str
    config: BacktestConfig
    metrics: dict[str, Any]
    equity_curve: pd.DataFrame
    trades: pd.DataFrame
    rejected_orders: pd.DataFrame
    signals_df: pd.DataFrame = field(repr=False)


class AShareBacktestEngine:
    """Lightweight event-driven daily backtester tailored to China A-Share trading rules."""

    def __init__(self, config: BacktestConfig | None = None) -> None:
        self.config = config or BacktestConfig.from_yaml()

    def get_price_limit_pct(self, symbol: str, stock_name: str = "") -> float:
        """Determine daily price limit percentage by board and ST status."""
        upper_name = stock_name.upper()
        if "ST" in upper_name:
            return self.config.limit_pct_st

        code = "".join(ch for ch in str(symbol) if ch.isdigit())[-6:]
        if code.startswith(("300", "301", "688", "689")):
            return self.config.limit_pct_growth
        if code.startswith(("4", "8", "92")):
            return self.config.limit_pct_bse
        return self.config.limit_pct_main

    def calc_buy_fees(self, gross_amount: float) -> tuple[float, float]:
        """Return (commission, stamp_duty) for BUY order."""
        if gross_amount <= 0:
            return 0.0, 0.0
        comm = max(round(gross_amount * self.config.commission_rate, 2), self.config.min_commission)
        return comm, 0.0

    def calc_sell_fees(self, gross_amount: float) -> tuple[float, float]:
        """Return (commission, stamp_duty) for SELL order."""
        if gross_amount <= 0:
            return 0.0, 0.0
        comm = max(round(gross_amount * self.config.commission_rate, 2), self.config.min_commission)
        stamp = round(gross_amount * self.config.stamp_duty_rate, 2)
        return comm, stamp

    def calc_max_buy_shares(self, cash: float, exec_price: float) -> int:
        """Compute maximum buyable shares rounded down to 100-share lots after fees."""
        if exec_price <= 0 or cash <= 0:
            return 0
        lot = self.config.lot_size
        budget = min(cash, cash * max(min(self.config.position_pct, 1.0), 0.01))
        lot_cost_est = exec_price * lot * (1.0 + self.config.commission_rate)
        lots = int(budget // lot_cost_est)

        while lots > 0:
            shares = lots * lot
            gross = shares * exec_price
            comm, _ = self.calc_buy_fees(gross)
            if gross + comm <= cash + 1e-9 and gross + comm <= budget + max(self.config.min_commission, 1e-6):
                if gross + comm <= cash + 1e-9:
                    return shares
            lots -= 1
        return 0

    def run(
        self,
        df: pd.DataFrame,
        strategy: BaseStrategy | None = None,
        symbol: str = "000001",
        stock_name: str = "",
        benchmark_df: pd.DataFrame | None = None,
    ) -> BacktestResult:
        """Run backtest on standardized OHLCV DataFrame (or pre-signaled DataFrame if strategy is None)."""
        if df is None or df.empty:
            raise ValueError("回测输入行情 DataFrame 不能为空")

        sig_df = strategy.generate_signals(df) if strategy is not None else df.copy()
        sig_df = sig_df.sort_values("date", ascending=True).reset_index(drop=True)
        if "signal" not in sig_df.columns:
            raise ValueError("行情数据缺少 'signal' 列")
        if "signal_reason" not in sig_df.columns:
            sig_df["signal_reason"] = ""

        limit_pct = self.get_price_limit_pct(symbol, stock_name=stock_name)
        cash = float(self.config.initial_cash)
        available_shares = 0
        locked_shares = 0  # Shares bought today (locked under T+1 rule)
        avg_cost_with_fee = 0.0
        entry_total_cost = 0.0

        pending_signal: int = 0
        pending_reason: str = ""

        trades_log: list[dict[str, Any]] = []
        rejected_log: list[dict[str, Any]] = []
        equity_rows: list[dict[str, Any]] = []
        round_trip_pnls: list[float] = []

        prev_close: float | None = None

        def _try_execute_order(
            order_side: int,
            reason: str,
            bar_date: str,
            raw_price: float,
            bar_high: float,
            bar_low: float,
            limit_up: float | None,
            limit_down: float | None,
        ) -> bool:
            """Attempt to fill BUY (+1) or SELL (-1). Returns True if filled or terminal, False if limit-down sell deferred."""
            nonlocal cash, available_shares, locked_shares, avg_cost_with_fee, entry_total_cost

            if order_side == 1:
                total_held = available_shares + locked_shares
                if total_held > 0:
                    # Already holding position; skip duplicate entry in single-position mode
                    return True

                if limit_up is not None and raw_price >= limit_up - 1e-6:
                    rejected_log.append(
                        {
                            "date": bar_date,
                            "action": "BUY",
                            "code": "REJECTED_LIMIT_UP",
                            "price": raw_price,
                            "limit_price": limit_up,
                            "reason": f"触及涨停价({limit_up:.2f})买不进",
                        }
                    )
                    return True

                slipped = raw_price * (1.0 + self.config.slippage_rate)
                upper_bound = bar_high if bar_high >= raw_price else raw_price
                if limit_up is not None:
                    upper_bound = min(upper_bound, limit_up)
                exec_price = round(min(slipped, upper_bound), 4)

                shares_to_buy = self.calc_max_buy_shares(cash, exec_price)
                if shares_to_buy < self.config.lot_size:
                    rejected_log.append(
                        {
                            "date": bar_date,
                            "action": "BUY",
                            "code": "REJECTED_INSUFFICIENT_CASH",
                            "price": exec_price,
                            "limit_price": limit_up,
                            "reason": f"可用资金({cash:.2f})不足买入1手({self.config.lot_size}股)",
                        }
                    )
                    return True

                gross = round(shares_to_buy * exec_price, 2)
                comm, stamp = self.calc_buy_fees(gross)
                total_outflow = round(gross + comm + stamp, 2)
                cash = round(cash - total_outflow, 2)

                if self.config.t_plus_one:
                    locked_shares += shares_to_buy
                else:
                    available_shares += shares_to_buy

                entry_total_cost += total_outflow
                total_shares_now = available_shares + locked_shares
                avg_cost_with_fee = entry_total_cost / total_shares_now

                trades_log.append(
                    {
                        "date": bar_date,
                        "action": "BUY",
                        "price": round(exec_price, 3),
                        "shares": shares_to_buy,
                        "gross_amount": gross,
                        "commission": comm,
                        "stamp_duty": stamp,
                        "total_fee": round(comm + stamp, 2),
                        "net_cash_flow": -total_outflow,
                        "realized_pnl": 0.0,
                        "return_pct": 0.0,
                        "reason": reason or "策略买入信号",
                    }
                )
                return True

            if order_side == -1:
                total_held = available_shares + locked_shares
                if total_held <= 0:
                    return True

                if available_shares <= 0 and locked_shares > 0:
                    rejected_log.append(
                        {
                            "date": bar_date,
                            "action": "SELL",
                            "code": "REJECTED_T_PLUS_1",
                            "price": raw_price,
                            "limit_price": limit_down,
                            "reason": f"T+1交收限制：当日新买入{locked_shares}股冻结中，次日方可卖出",
                        }
                    )
                    return True

                if limit_down is not None and raw_price <= limit_down + 1e-6:
                    rejected_log.append(
                        {
                            "date": bar_date,
                            "action": "SELL",
                            "code": "REJECTED_LIMIT_DOWN",
                            "price": raw_price,
                            "limit_price": limit_down,
                            "reason": f"触及跌停价({limit_down:.2f})卖不出，顺延下一交易日",
                        }
                    )
                    # Return False so pending sell stays active for the next bar!
                    return False

                slipped = raw_price * (1.0 - self.config.slippage_rate)
                lower_bound = bar_low if bar_low <= raw_price else raw_price
                if limit_down is not None:
                    lower_bound = max(lower_bound, limit_down)
                exec_price = round(max(slipped, lower_bound), 4)

                shares_to_sell = available_shares
                gross = round(shares_to_sell * exec_price, 2)
                comm, stamp = self.calc_sell_fees(gross)
                net_inflow = round(gross - comm - stamp, 2)
                cash = round(cash + net_inflow, 2)

                cost_basis_sold = round(avg_cost_with_fee * shares_to_sell, 2)
                realized_pnl = round(net_inflow - cost_basis_sold, 2)
                ret_pct = round((realized_pnl / cost_basis_sold) * 100.0, 2) if cost_basis_sold > 0 else 0.0
                round_trip_pnls.append(realized_pnl)

                available_shares = 0
                if locked_shares == 0:
                    entry_total_cost = 0.0
                    avg_cost_with_fee = 0.0
                else:
                    entry_total_cost = avg_cost_with_fee * locked_shares

                trades_log.append(
                    {
                        "date": bar_date,
                        "action": "SELL",
                        "price": round(exec_price, 3),
                        "shares": shares_to_sell,
                        "gross_amount": gross,
                        "commission": comm,
                        "stamp_duty": stamp,
                        "total_fee": round(comm + stamp, 2),
                        "net_cash_flow": net_inflow,
                        "realized_pnl": realized_pnl,
                        "return_pct": ret_pct,
                        "reason": reason or "策略卖出信号",
                    }
                )
                return True

            return True

        for _, row in sig_df.iterrows():
            bar_date = str(row["date"])
            o_price = float(row["open"])
            h_price = float(row["high"])
            l_price = float(row["low"])
            c_price = float(row["close"])

            # Morning settlement: unlock shares bought on previous trading days
            if locked_shares > 0:
                available_shares += locked_shares
                locked_shares = 0

            limit_up: float | None = None
            limit_down: float | None = None
            if prev_close is not None and prev_close > 0:
                limit_up = round_price_ashare(prev_close * (1.0 + limit_pct / 100.0))
                limit_down = round_price_ashare(prev_close * (1.0 - limit_pct / 100.0))

            # 1. In 'next_open' mode (or deferred limit-down sell), execute pending order at today's open
            if pending_signal != 0:
                done = _try_execute_order(
                    order_side=pending_signal,
                    reason=pending_reason,
                    bar_date=bar_date,
                    raw_price=o_price,
                    bar_high=h_price,
                    bar_low=l_price,
                    limit_up=limit_up,
                    limit_down=limit_down,
                )
                if done:
                    pending_signal = 0
                    pending_reason = ""

            # 2. Evaluate today's bar signal(s)
            bar_sig = int(row.get("signal", 0) or 0)
            bar_reason = str(row.get("signal_reason", "") or "")

            if self.config.execution_mode == "same_close":
                if bar_sig != 0:
                    done = _try_execute_order(
                        order_side=bar_sig,
                        reason=bar_reason,
                        bar_date=bar_date,
                        raw_price=c_price,
                        bar_high=h_price,
                        bar_low=l_price,
                        limit_up=limit_up,
                        limit_down=limit_down,
                    )
                    if not done:
                        pending_signal = bar_sig
                        pending_reason = bar_reason
                # Optional same-day secondary signal hook (used by unit test to verify intraday T+1 block)
                post_sig = int(row.get("intraday_after_buy_signal", 0) or 0)
                if post_sig != 0:
                    _try_execute_order(
                        order_side=post_sig,
                        reason="同日回转卖出测试",
                        bar_date=bar_date,
                        raw_price=c_price,
                        bar_high=h_price,
                        bar_low=l_price,
                        limit_up=limit_up,
                        limit_down=limit_down,
                    )
            else:
                # Standard 'next_open' mode: queue signal for tomorrow's open (do not overwrite an unfilled limit-down sell)
                if pending_signal == -1:
                    pass
                elif bar_sig != 0:
                    pending_signal = bar_sig
                    pending_reason = bar_reason

            # 3. End-of-day mark-to-market valuation
            total_shares = available_shares + locked_shares
            mkt_val = round(total_shares * c_price, 2)
            equity = round(cash + mkt_val, 2)
            equity_rows.append(
                {
                    "date": bar_date,
                    "close": c_price,
                    "cash": cash,
                    "shares": total_shares,
                    "available_shares": available_shares,
                    "locked_shares": locked_shares,
                    "market_value": mkt_val,
                    "equity": equity,
                }
            )
            prev_close = c_price

        eq_df = pd.DataFrame(equity_rows)
        eq_df["nav"] = eq_df["equity"] / self.config.initial_cash
        eq_df["peak_equity"] = eq_df["equity"].cummax()
        eq_df["drawdown_pct"] = (
            (eq_df["equity"] - eq_df["peak_equity"]) / eq_df["peak_equity"] * 100.0
        ).round(4)

        # Align CSI 300 benchmark curve if provided
        if benchmark_df is not None and not benchmark_df.empty:
            bm = benchmark_df[["date", "close"]].copy().rename(columns={"close": "bm_close"})
            bm["date"] = pd.to_datetime(bm["date"]).dt.strftime("%Y-%m-%d")
            eq_df = eq_df.merge(bm, on="date", how="left")
            eq_df["bm_close"] = eq_df["bm_close"].ffill().bfill()
            if eq_df["bm_close"].notna().any() and float(eq_df["bm_close"].iloc[0]) > 0:
                eq_df["benchmark_nav"] = eq_df["bm_close"] / float(eq_df["bm_close"].iloc[0])
            else:
                eq_df["benchmark_nav"] = 1.0
            eq_df = eq_df.drop(columns=["bm_close"])
        else:
            # Default buy-and-hold underlying stock as reference if CSI 300 not passed
            first_c = float(eq_df["close"].iloc[0]) if len(eq_df) > 0 else 1.0
            eq_df["benchmark_nav"] = eq_df["close"] / first_c if first_c > 0 else 1.0

        trades_df = pd.DataFrame(trades_log)
        rejected_df = pd.DataFrame(rejected_log)
        metrics = self._compute_metrics(eq_df, trades_df, round_trip_pnls)

        return BacktestResult(
            symbol=symbol,
            strategy_name=strategy.name if strategy is not None else "自定义信号",
            config=self.config,
            metrics=metrics,
            equity_curve=eq_df.drop(columns=["peak_equity"]),
            trades=trades_df,
            rejected_orders=rejected_df,
            signals_df=sig_df,
        )

    def _compute_metrics(
        self,
        eq_df: pd.DataFrame,
        trades_df: pd.DataFrame,
        round_trip_pnls: list[float],
    ) -> dict[str, Any]:
        init_cash = self.config.initial_cash
        final_eq = float(eq_df["equity"].iloc[-1])
        total_ret_pct = ((final_eq / init_cash) - 1.0) * 100.0

        n_days = len(eq_df)
        if n_days > 1 and final_eq > 0:
            ann_ret_pct = ((final_eq / init_cash) ** (252.0 / n_days) - 1.0) * 100.0
        else:
            ann_ret_pct = 0.0

        max_dd_pct = abs(float(eq_df["drawdown_pct"].min())) if not eq_df.empty else 0.0

        daily_rets = eq_df["nav"].pct_change().dropna()
        if len(daily_rets) > 2 and float(daily_rets.std()) > 1e-12:
            sharpe = float((daily_rets.mean() / daily_rets.std()) * np.sqrt(252.0))
        else:
            sharpe = 0.0

        bm_ret_pct = (float(eq_df["benchmark_nav"].iloc[-1]) - 1.0) * 100.0
        excess_ret_pct = total_ret_pct - bm_ret_pct

        wins = [p for p in round_trip_pnls if p > 0]
        losses = [abs(p) for p in round_trip_pnls if p < 0]
        n_rounds = len(round_trip_pnls)
        win_rate = (len(wins) / n_rounds * 100.0) if n_rounds > 0 else 0.0
        avg_win = float(np.mean(wins)) if wins else 0.0
        avg_loss = float(np.mean(losses)) if losses else 0.0
        if avg_loss > 0:
            pl_ratio = round(avg_win / avg_loss, 2)
        elif avg_win > 0:
            pl_ratio = 99.99
        else:
            pl_ratio = 0.0

        total_comm = float(trades_df["commission"].sum()) if not trades_df.empty else 0.0
        total_stamp = float(trades_df["stamp_duty"].sum()) if not trades_df.empty else 0.0

        return {
            "initial_cash": round(init_cash, 2),
            "final_equity": round(final_eq, 2),
            "total_return_pct": round(total_ret_pct, 2),
            "annualized_return_pct": round(ann_ret_pct, 2),
            "benchmark_return_pct": round(bm_ret_pct, 2),
            "excess_return_pct": round(excess_ret_pct, 2),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "sharpe_ratio": round(sharpe, 2),
            "win_rate_pct": round(win_rate, 2),
            "profit_loss_ratio": pl_ratio,
            "total_round_trips": n_rounds,
            "total_orders_filled": len(trades_df),
            "total_commission": round(total_comm, 2),
            "total_stamp_duty": round(total_stamp, 2),
            "total_fees": round(total_comm + total_stamp, 2),
        }
