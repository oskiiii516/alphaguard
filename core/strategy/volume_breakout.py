"""Example Template 2: Volume Box Breakout & Bottom Anomaly Strategy (`volume_breakout`)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.strategy.base import BaseStrategy, ParamSpec


class VolumeBreakoutStrategy(BaseStrategy):
    """放量突破/底部异动初筛策略：放量突破近 N 日平台高点且上影线受控买入，跌破防守均线卖出。"""

    strategy_id = "volume_breakout"
    name = "放量突破与平台异动策略"
    description = (
        "收盘价突破过去 N 个交易日箱体最高收盘价，同时当日成交量达到均量的 K 倍以上且收实体阳线时触发买入；"
        "收盘跌破短期防守均线时触发离场。"
    )
    params_schema = [
        ParamSpec(
            name="box_window",
            label="箱体突破回看天数",
            param_type="int",
            default=20,
            min_val=5,
            max_val=90,
            step=5,
            help_text="过去 N 个交易日（不含当日）的最高收盘价作为平台压力位",
        ),
        ParamSpec(
            name="vol_window",
            label="基准均量周期",
            param_type="int",
            default=10,
            min_val=5,
            max_val=30,
            step=5,
            help_text="计算平均成交量的回看窗口",
        ),
        ParamSpec(
            name="vol_multiplier",
            label="放量倍数阈值",
            param_type="float",
            default=1.8,
            min_val=1.1,
            max_val=5.0,
            step=0.1,
            help_text="当日成交量 / 基准均量 >= 该倍数视为有效放量",
        ),
        ParamSpec(
            name="defense_ma",
            label="破位止损均线周期",
            param_type="int",
            default=10,
            min_val=5,
            max_val=30,
            step=5,
            help_text="收盘跌破该均线触发卖出保护",
        ),
    ]

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        if out.empty:
            out["signal"] = pd.Series(dtype=int)
            out["signal_reason"] = pd.Series(dtype=str)
            out["score"] = pd.Series(dtype=float)
            return out

        box_w = int(self.params["box_window"])
        vol_w = int(self.params["vol_window"])
        vol_mult = float(self.params["vol_multiplier"])
        def_ma = int(self.params["defense_ma"])

        # Strictly shift(1) to avoid look-ahead bias on the current bar
        out["prev_box_high"] = out["close"].shift(1).rolling(box_w, min_periods=box_w).max()
        out["prev_vol_avg"] = out["volume"].shift(1).rolling(vol_w, min_periods=vol_w).mean()
        out["ma_defense"] = out["close"].rolling(def_ma, min_periods=def_ma).mean()

        vol_ratio = out["volume"] / out["prev_vol_avg"].replace(0, np.nan)
        out["vol_ratio"] = vol_ratio.fillna(0.0)

        # Control upper shadow: close must be in upper 65% of the day's trading range
        bar_range = (out["high"] - out["low"]).replace(0, np.nan)
        close_strength = ((out["close"] - out["low"]) / bar_range).fillna(1.0)

        breakout_buy = (
            (out["close"] > out["prev_box_high"])
            & (out["close"].shift(1) <= out["prev_box_high"].shift(1).fillna(np.inf))
            & (out["vol_ratio"] >= vol_mult)
            & (out["close"] > out["open"])
            & (close_strength >= 0.60)
        )

        breakdown_sell = (out["close"] < out["ma_defense"]) & (
            out["close"].shift(1) >= out["ma_defense"].shift(1)
        )

        out["signal"] = 0
        out["signal_reason"] = ""

        for idx in out.index[breakout_buy]:
            vr = out.loc[idx, "vol_ratio"]
            out.loc[idx, "signal"] = 1
            out.loc[idx, "signal_reason"] = f"放量{vr:.1f}倍突破{box_w}日箱体平台"

        sell_mask = breakdown_sell & ~breakout_buy
        out.loc[sell_mask, "signal"] = -1
        out.loc[sell_mask, "signal_reason"] = f"跌破MA{def_ma}短期防守线止盈/止损"

        breakout_pct = (
            (out["close"] - out["prev_box_high"]) / out["prev_box_high"].replace(0, np.nan)
        ).fillna(0.0) * 100.0
        out["score"] = (out["vol_ratio"].clip(0, 8) * 10.0 + breakout_pct.clip(0, 10) * 3.0).round(2)

        return out
