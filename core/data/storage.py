"""SQLite incremental local storage for market bars, stock metadata, portfolio, and AI radar."""

from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import pandas as pd

from core.config_loader import get_db_path
from core.data.base import STANDARD_OHLCV_COLUMNS


class LocalStorage:
    """Thread-safe SQLite manager handling incremental bar caching and system tables."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else get_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS daily_bars (
                    market      TEXT NOT NULL,
                    symbol      TEXT NOT NULL,
                    asset_type  TEXT NOT NULL DEFAULT 'STOCK',
                    adjust      TEXT NOT NULL DEFAULT 'qfq',
                    date        TEXT NOT NULL,
                    open        REAL NOT NULL,
                    high        REAL NOT NULL,
                    low         REAL NOT NULL,
                    close       REAL NOT NULL,
                    volume      REAL NOT NULL,
                    amount      REAL NOT NULL,
                    pct_chg     REAL NOT NULL,
                    turnover    REAL NOT NULL,
                    updated_at  TEXT NOT NULL,
                    PRIMARY KEY (market, symbol, asset_type, adjust, date)
                );

                CREATE INDEX IF NOT EXISTS idx_daily_bars_lookup
                    ON daily_bars (market, symbol, asset_type, adjust, date);

                CREATE TABLE IF NOT EXISTS bar_sync_ranges (
                    market        TEXT NOT NULL,
                    symbol        TEXT NOT NULL,
                    asset_type    TEXT NOT NULL DEFAULT 'STOCK',
                    adjust        TEXT NOT NULL DEFAULT 'qfq',
                    covered_start TEXT NOT NULL,
                    covered_end   TEXT NOT NULL,
                    updated_at    TEXT NOT NULL,
                    PRIMARY KEY (market, symbol, asset_type, adjust)
                );

                CREATE TABLE IF NOT EXISTS stock_universe (
                    market        TEXT NOT NULL,
                    symbol        TEXT NOT NULL,
                    name          TEXT NOT NULL,
                    latest_price  REAL DEFAULT 0.0,
                    pct_chg       REAL DEFAULT 0.0,
                    amount        REAL DEFAULT 0.0,
                    turnover      REAL DEFAULT 0.0,
                    updated_at    TEXT NOT NULL,
                    PRIMARY KEY (market, symbol)
                );

                CREATE TABLE IF NOT EXISTS portfolio_positions (
                    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
                    market                  TEXT NOT NULL DEFAULT 'CN',
                    symbol                  TEXT NOT NULL,
                    name                    TEXT NOT NULL DEFAULT '',
                    pool_type               TEXT NOT NULL DEFAULT 'HOLDING', -- HOLDING or WATCHLIST
                    cost_price              REAL NOT NULL DEFAULT 0.0,
                    shares                  INTEGER NOT NULL DEFAULT 0,
                    highest_price_since_buy REAL NOT NULL DEFAULT 0.0,
                    buy_date                TEXT NOT NULL DEFAULT '',
                    buy_logic               TEXT NOT NULL DEFAULT '',
                    expected_holding_period TEXT NOT NULL DEFAULT '',
                    max_position_pct        REAL NOT NULL DEFAULT 20.0,
                    hard_stop_loss_pct      REAL DEFAULT 7.0,
                    hard_stop_loss_price    REAL DEFAULT NULL,
                    ma_defense_period       INTEGER DEFAULT 20,
                    take_profit_tiers_json  TEXT NOT NULL DEFAULT '[]',
                    trailing_drawdown_pct   REAL DEFAULT 5.0,
                    trailing_min_profit_pct REAL DEFAULT 8.0,
                    notes                   TEXT NOT NULL DEFAULT '',
                    is_active               INTEGER NOT NULL DEFAULT 1,
                    created_at              TEXT NOT NULL,
                    updated_at              TEXT NOT NULL,
                    UNIQUE(market, symbol, pool_type)
                );

                CREATE TABLE IF NOT EXISTS alert_history (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_date   TEXT NOT NULL,
                    market       TEXT NOT NULL DEFAULT 'CN',
                    symbol       TEXT NOT NULL,
                    rule_code    TEXT NOT NULL,
                    severity     TEXT NOT NULL,
                    title        TEXT NOT NULL,
                    message      TEXT NOT NULL,
                    pushed       INTEGER NOT NULL DEFAULT 0,
                    created_at   TEXT NOT NULL,
                    UNIQUE(alert_date, market, symbol, rule_code)
                );

                CREATE TABLE IF NOT EXISTS ai_radar_cache (
                    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_date               TEXT NOT NULL,
                    market                  TEXT NOT NULL DEFAULT 'CN',
                    symbol                  TEXT NOT NULL,
                    name                    TEXT NOT NULL DEFAULT '',
                    catalyst_summary        TEXT NOT NULL,
                    risk_flags_json         TEXT NOT NULL,
                    risk_level              TEXT NOT NULL,
                    discipline_suggestion   TEXT NOT NULL,
                    raw_context_summary     TEXT NOT NULL DEFAULT '',
                    model_name              TEXT NOT NULL DEFAULT '',
                    created_at              TEXT NOT NULL,
                    UNIQUE(scan_date, market, symbol)
                );
                """
            )

    # ------------------------------------------------------------------
    # Daily Bars Incremental Cache Operations
    # ------------------------------------------------------------------
    def get_cached_date_bounds(
        self,
        market: str,
        symbol: str,
        asset_type: str = "STOCK",
        adjust: str = "qfq",
    ) -> tuple[str | None, str | None, int]:
        """Return (min_date, max_date, count) in YYYY-MM-DD format for cached bars."""
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT MIN(date) AS min_d, MAX(date) AS max_d, COUNT(*) AS cnt
                FROM daily_bars
                WHERE market = ? AND symbol = ? AND asset_type = ? AND adjust = ?
                """,
                (market, symbol, asset_type, adjust),
            ).fetchone()
            if not row or row["cnt"] == 0:
                return None, None, 0
            return row["min_d"], row["max_d"], int(row["cnt"])

    def load_daily_bars(
        self,
        market: str,
        symbol: str,
        start_date: str,
        end_date: str,
        asset_type: str = "STOCK",
        adjust: str = "qfq",
    ) -> pd.DataFrame:
        """Read cached OHLCV bars between start_date and end_date (YYYY-MM-DD)."""
        with self.connect() as conn:
            df = pd.read_sql_query(
                """
                SELECT date, open, high, low, close, volume, amount, pct_chg, turnover
                FROM daily_bars
                WHERE market = ?
                  AND symbol = ?
                  AND asset_type = ?
                  AND adjust = ?
                  AND date >= ?
                  AND date <= ?
                ORDER BY date ASC
                """,
                conn,
                params=(market, symbol, asset_type, adjust, start_date, end_date),
            )
        if df.empty:
            return pd.DataFrame(columns=STANDARD_OHLCV_COLUMNS)
        return df[STANDARD_OHLCV_COLUMNS]

    def upsert_daily_bars(
        self,
        df: pd.DataFrame,
        market: str,
        symbol: str,
        asset_type: str = "STOCK",
        adjust: str = "qfq",
    ) -> int:
        """Upsert standardized OHLCV rows into SQLite. Returns number of rows written."""
        if df is None or df.empty:
            return 0

        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        records = [
            (
                market,
                symbol,
                asset_type,
                adjust,
                str(row["date"]),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                float(row["volume"]),
                float(row["amount"]),
                float(row["pct_chg"]),
                float(row["turnover"]),
                now_iso,
            )
            for _, row in df.iterrows()
        ]
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO daily_bars (
                    market, symbol, asset_type, adjust, date,
                    open, high, low, close, volume, amount, pct_chg, turnover, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market, symbol, asset_type, adjust, date) DO UPDATE SET
                    open = excluded.open,
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    volume = excluded.volume,
                    amount = excluded.amount,
                    pct_chg = excluded.pct_chg,
                    turnover = excluded.turnover,
                    updated_at = excluded.updated_at
                """,
                records,
            )
        return len(records)

    def get_covered_range(
        self,
        market: str,
        symbol: str,
        asset_type: str = "STOCK",
        adjust: str = "qfq",
    ) -> tuple[str | None, str | None]:
        """Return (covered_start, covered_end) calendar dates already synced from remote."""
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT covered_start, covered_end
                FROM bar_sync_ranges
                WHERE market = ? AND symbol = ? AND asset_type = ? AND adjust = ?
                """,
                (market, symbol, asset_type, adjust),
            ).fetchone()
            if not row:
                return None, None
            return str(row["covered_start"]), str(row["covered_end"])

    def update_covered_range(
        self,
        market: str,
        symbol: str,
        req_start: str,
        req_end: str,
        asset_type: str = "STOCK",
        adjust: str = "qfq",
    ) -> None:
        """Expand or initialize the synced calendar range for (market, symbol, asset_type, adjust)."""
        cur_start, cur_end = self.get_covered_range(market, symbol, asset_type, adjust)
        new_start = min(cur_start, req_start) if cur_start else req_start
        new_end = max(cur_end, req_end) if cur_end else req_end
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO bar_sync_ranges (
                    market, symbol, asset_type, adjust, covered_start, covered_end, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market, symbol, asset_type, adjust) DO UPDATE SET
                    covered_start = excluded.covered_start,
                    covered_end = excluded.covered_end,
                    updated_at = excluded.updated_at
                """,
                (market, symbol, asset_type, adjust, new_start, new_end, now_iso),
            )

    def clear_symbol_bars(
        self,
        market: str,
        symbol: str,
        asset_type: str = "STOCK",
        adjust: str = "qfq",
    ) -> None:
        """Clear cached bars and sync range metadata for a symbol."""
        with self.connect() as conn:
            conn.execute(
                """
                DELETE FROM daily_bars
                WHERE market = ? AND symbol = ? AND asset_type = ? AND adjust = ?
                """,
                (market, symbol, asset_type, adjust),
            )
            conn.execute(
                """
                DELETE FROM bar_sync_ranges
                WHERE market = ? AND symbol = ? AND asset_type = ? AND adjust = ?
                """,
                (market, symbol, asset_type, adjust),
            )

    # ------------------------------------------------------------------
    # Stock Universe Cache Operations
    # ------------------------------------------------------------------
    def save_stock_universe(self, market: str, df: pd.DataFrame) -> int:
        if df is None or df.empty:
            return 0
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        records = [
            (
                market,
                str(r["symbol"]),
                str(r["name"]),
                float(r.get("latest_price", 0.0) or 0.0),
                float(r.get("pct_chg", 0.0) or 0.0),
                float(r.get("amount", 0.0) or 0.0),
                float(r.get("turnover", 0.0) or 0.0),
                now_iso,
            )
            for _, r in df.iterrows()
        ]
        with self.connect() as conn:
            conn.executemany(
                """
                INSERT INTO stock_universe (
                    market, symbol, name, latest_price, pct_chg, amount, turnover, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market, symbol) DO UPDATE SET
                    name = excluded.name,
                    latest_price = excluded.latest_price,
                    pct_chg = excluded.pct_chg,
                    amount = excluded.amount,
                    turnover = excluded.turnover,
                    updated_at = excluded.updated_at
                """,
                records,
            )
        return len(records)

    def load_stock_universe(self, market: str = "CN") -> tuple[pd.DataFrame, str | None]:
        """Return (universe_df, last_updated_iso)."""
        with self.connect() as conn:
            df = pd.read_sql_query(
                """
                SELECT symbol, name, latest_price, pct_chg, amount, turnover, updated_at
                FROM stock_universe
                WHERE market = ?
                ORDER BY amount DESC, symbol ASC
                """,
                conn,
                params=(market,),
            )
        if df.empty:
            return df, None
        latest_ts = str(df["updated_at"].max())
        return df.drop(columns=["updated_at"]), latest_ts

    def get_cache_stats(self) -> dict[str, int | str]:
        """Return summary metrics for UI status panel."""
        with self.connect() as conn:
            bar_row = conn.execute(
                "SELECT COUNT(*) AS total_bars, COUNT(DISTINCT symbol) AS symbols, MAX(date) AS latest_date FROM daily_bars"
            ).fetchone()
            uni_row = conn.execute(
                "SELECT COUNT(*) AS uni_cnt, MAX(updated_at) AS uni_updated FROM stock_universe"
            ).fetchone()
            radar_row = conn.execute(
                "SELECT COUNT(*) AS radar_cnt FROM ai_radar_cache"
            ).fetchone()
        return {
            "db_path": str(self.db_path),
            "cached_symbols": int(bar_row["symbols"] or 0),
            "total_bars": int(bar_row["total_bars"] or 0),
            "latest_bar_date": str(bar_row["latest_date"] or "无"),
            "universe_count": int(uni_row["uni_cnt"] or 0),
            "universe_updated_at": str(uni_row["uni_updated"] or "未缓存"),
            "ai_radar_reports": int(radar_row["radar_cnt"] or 0),
        }
