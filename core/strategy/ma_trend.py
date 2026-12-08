"""Example Template 1: Moving Average Trend & Pullback Strategy (`ma_trend`)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.strategy.base import BaseStrategy, ParamSpec


class MATrendStrategy(BaseStrategy):
    """均线趋势与回踩策略：多头趋势金叉或回踩慢线企稳买入，跌破防守均线离场。"""

    strategy_id = "ma_trend"
    name = "均线趋势与回踩策略"
    description = (
        "当短期均线上穿中期趋势均线（且中期均线斜率向上），或在多头排列中回踩中期均线附近收阳企稳时发出买入信号；"
        "收盘跌破防守均线时发出离场信号。"
    )
    params_schema = [
        ParamSpec(
            name="fast_window",
            label="短期均线周期",
            param_type="int",
            default=5,
            min_val=3,
            max_val=30,
            step=1,
            help_text="短期攻击均线周期（如 MA5 或 MA10）",
        ),
        ParamSpec(
            name="slow_window",
            label="中期趋势均线周期",
            param_type="int",
            default=20,
            min_val=10,
            max_val=120,
            step=5,
            help_text="中期核心趋势均线周期（如 MA20 或 MA30）",
        ),
        ParamSpec(
            name="exit_window",
            label="破位离场均线周期",
            param_type="int",
            default=20,
            min_val=5,
            max_val=60,
            step=5,
            help_text="收盘价跌破该均线触发卖出信号",
        ),
        ParamSpec(
            name="pullback_tol_pct",
            label="回踩容差幅度 (%)",
            param_type="float",
            default=2.0,
            min_val=0.5,
            max_val=5.0,
            step=0.5,
            help_text="多头趋势中最低价回踩慢线上方 X% 以内并收阳视为回踩企稳",
        ),
    ]

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        if out.empty:
            out["signal"] = pd.Series(dtype=int)
            out["signal_reason"] = pd.Series(dtype=str)
            out["score"] = pd.Series(dtype=float)
            return out

        fast_w = int(self.params["fast_window"])
        slow_w = max(int(self.params["slow_window"]), fast_w + 1)
        exit_w = int(self.params["exit_window"])
        tol = float(self.params["pullback_tol_pct"]) / 100.0

        out["ma_fast"] = out["close"].rolling(fast_w, min_periods=fast_w).mean()
        out["ma_slow"] = out["close"].rolling(slow_w, min_periods=slow_w).mean()
        out["ma_exit"] = out["close"].rolling(exit_w, min_periods=exit_w).mean()
        out["vol_ma5"] = out["volume"].rolling(5, min_periods=1).mean()

        slow_rising = out["ma_slow"] > out["ma_slow"].shift(1)

        # Trigger A: Fast MA crosses above Slow MA while Slow MA is rising and close > Slow MA
        golden_cross = (
            (out["ma_fast"] > out["ma_slow"])
            & (out["ma_fast"].shift(1) <= out["ma_slow"].shift(1))
            & slow_rising
            & (out["close"] > out["ma_slow"])
        )

        # Trigger B: Bullish alignment pullback to ma_slow support with bullish candle recovery
        pullback_bounce = (
            (out["ma_fast"] > out["ma_slow"])
            & slow_rising
            & (out["low"] <= out["ma_slow"] * (1.0 + tol))
            & (out["close"] > out["ma_slow"])
            & (out["close"] > out["open"])
            & (out["close"] > out["close"].shift(1))
        )

        # Exit trigger: Close breaks below exit MA
        exit_cond = (out["close"] < out["ma_exit"]) & (
            out["close"].shift(1) >= out["ma_exit"].shift(1)
        )

        out["signal"] = 0
        out["signal_reason"] = ""

        buy_mask = golden_cross | pullback_bounce
        out.loc[golden_cross, "signal_reason"] = f"MA{fast_w}上穿上升MA{slow_w}趋势金叉"
        out.loc[pullback_bounce & ~golden_cross, "signal_reason"] = (
            f"多头趋势回踩MA{slow_w}支撑企稳收阳"
        )
        out.loc[buy_mask, "signal"] = 1

        out.loc[exit_cond & ~buy_mask, "signal"] = -1
        out.loc[exit_cond & ~buy_mask, "signal_reason"] = f"收盘跌破MA{exit_w}防守线离场"

        # Ranking score for screener: trend strength + moderate volume ratio
        trend_spread = ((out["ma_fast"] - out["ma_slow"]) / out["ma_slow"].replace(0, np.nan)) * 100
        vol_ratio = out["volume"] / out["vol_ma5"].replace(0, np.nan)
        out["score"] = (trend_spread.fillna(0.0) * 5.0 + vol_ratio.clip(0, 5).fillna(0.0) * 10.0).round(2)

        return out
