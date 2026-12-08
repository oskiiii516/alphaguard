"""Abstract base interface for market data adapters (extensible to US/HK markets)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal

import pandas as pd

STANDARD_OHLCV_COLUMNS: list[str] = [
    "date",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "pct_chg",
    "turnover",
]

AdjustType = Literal["qfq", "hfq", "none"]


class DataFetchError(RuntimeError):
    """Raised when both primary and fallback data sources fail cleanly."""


class BaseMarketAdapter(ABC):
    """Abstract base adapter guaranteeing standardized OHLCV DataFrames."""

    market: str = "BASE"

    @abstractmethod
    def normalize_symbol(self, symbol: str) -> str:
        """Normalize user input symbol into canonical ticker code (e.g. '600519')."""

    @abstractmethod
    def get_daily_bars(
        self,
        symbol: str,
        start_date: str,
        end_date: str,
        adjust: AdjustType = "qfq",
        use_cache: bool = True,
    ) -> pd.DataFrame:
        """Return standardized daily OHLCV DataFrame sorted by date ascending.

        Columns strictly match STANDARD_OHLCV_COLUMNS:
        date (YYYY-MM-DD str), open, high, low, close, volume, amount, pct_chg, turnover.
        """

    @abstractmethod
    def get_index_daily_bars(
        self,
        symbol: str,
        start_date: str,
        end_date: str,
        use_cache: bool = True,
    ) -> pd.DataFrame:
        """Return standardized daily OHLCV DataFrame for market benchmarks (e.g. CSI 300)."""

    @abstractmethod
    def get_stock_list(self, force_refresh: bool = False) -> pd.DataFrame:
        """Return standardized universe DataFrame with at least:
        symbol, name, latest_price, pct_chg, amount, turnover.
        """

    @staticmethod
    def validate_and_format_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
        """Enforce standard column order, numeric types, and ascending date sort."""
        if df is None or df.empty:
            return pd.DataFrame(columns=STANDARD_OHLCV_COLUMNS)

        out = df.copy()
        out["date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")

        numeric_cols = [c for c in STANDARD_OHLCV_COLUMNS if c != "date"]
        for col in numeric_cols:
            if col not in out.columns:
                out[col] = 0.0
            out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0.0)

        out = (
            out[STANDARD_OHLCV_COLUMNS]
            .drop_duplicates(subset=["date"], keep="last")
            .sort_values("date", ascending=True)
            .reset_index(drop=True)
        )
        return out
