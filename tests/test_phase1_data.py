"""Phase 1 acceptance & unit tests for AShareAdapter and LocalStorage."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.data.base import STANDARD_OHLCV_COLUMNS
from core.data.cn_ashare import AShareAdapter
from core.data.storage import LocalStorage


def test_two_stocks_fetch_cache_hit_and_incremental_sync(tmp_path: Path) -> None:
    """Verify live fetch for 2 A-share tickers, second-read SQLite cache hit, and incremental sync."""
    db_file = tmp_path / "test_phase1.db"
    storage = LocalStorage(db_path=db_file)
    adapter = AShareAdapter(storage=storage)

    symbols = ["600519", "300750"]  # 沪市主板: 贵州茅台, 深市创业板: 宁德时代

    for sym in symbols:
        # 1. First fetch: cold cache -> remote pull (up to 2026-11-20)
        t0 = time.perf_counter()
        df1 = adapter.get_daily_bars(sym, start_date="2026-10-01", end_date="2026-11-20", adjust="qfq")
        elapsed_cold = (time.perf_counter() - t0) * 1000

        assert not df1.empty, f"{sym} 返回数据不应为空"
        assert list(df1.columns) == STANDARD_OHLCV_COLUMNS
        assert adapter.last_fetch_meta["cache_hit"] is False
        assert adapter.last_fetch_meta["incremental_fetched"] == len(df1)
        assert (df1["close"] > 0).all()

        # 2. Second fetch on identical range: 100% SQLite cache hit
        t1 = time.perf_counter()
        df2 = adapter.get_daily_bars(sym, start_date="2026-10-01", end_date="2026-11-20", adjust="qfq")
        elapsed_warm = (time.perf_counter() - t1) * 1000

        assert adapter.last_fetch_meta["cache_hit"] is True
        assert adapter.last_fetch_meta["incremental_fetched"] == 0
        assert adapter.last_fetch_meta["source"] == "SQLite_Cache"
        assert df1.equals(df2)
        assert elapsed_warm < elapsed_cold

        # 3. Third fetch extending end_date to 2026-12-08: incremental tail sync
        df3 = adapter.get_daily_bars(sym, start_date="2026-10-01", end_date="2026-12-08", adjust="qfq")
        assert len(df3) > len(df1)
        assert adapter.last_fetch_meta["cache_hit"] is False
        assert adapter.last_fetch_meta["incremental_fetched"] == len(df3) - len(df1)


def test_baostock_fallback_and_benchmark_index(tmp_path: Path) -> None:
    """Verify Baostock fallback source and CSI 300 benchmark index standardization."""
    db_file = tmp_path / "test_fallback.db"
    storage = LocalStorage(db_path=db_file)
    adapter = AShareAdapter(storage=storage)

    import datetime as dt

    df_bs = adapter._fetch_from_baostock(
        code="600519",
        start_dt=dt.date(2026, 11, 16),
        end_dt=dt.date(2026, 12, 8),
        adjust="qfq",
        is_index=False,
    )
    assert not df_bs.empty
    assert list(df_bs.columns) == STANDARD_OHLCV_COLUMNS

    df_idx = adapter.get_index_daily_bars("000300", start_date="2026-11-16", end_date="2026-12-08")
    assert not df_idx.empty
    assert list(df_idx.columns) == STANDARD_OHLCV_COLUMNS

    # Second read of index hits SQLite cache
    df_idx_cached = adapter.get_index_daily_bars("000300", start_date="2026-11-16", end_date="2026-12-08")
    assert adapter.last_fetch_meta["cache_hit"] is True
    assert df_idx.equals(df_idx_cached)


def test_ex_dividend_overlap_mismatch_triggers_full_refetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """1. 除权检测验证：增量拉取重叠最新1个交易日，若close与本地缓存不一致，自动全量重新拉取并覆盖缓存。"""
    import datetime as dt
    import pandas as pd

    storage = LocalStorage(db_path=tmp_path / "test_ex_div.db")
    adapter = AShareAdapter(
        storage=storage,
        enable_throttle=False,
        now_fn=lambda: dt.datetime(2026, 12, 8, 18, 0, 0),
    )

    pre_div_bars = pd.DataFrame(
        [
            {"date": "2026-11-18", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1e6, "amount": 1e8, "pct_chg": 0.5, "turnover": 1.0},
            {"date": "2026-11-19", "open": 100.0, "high": 102.0, "low": 99.5, "close": 101.0, "volume": 1e6, "amount": 1e8, "pct_chg": 1.0, "turnover": 1.1},
            {"date": "2026-11-20", "open": 101.0, "high": 103.0, "low": 100.5, "close": 102.0, "volume": 1e6, "amount": 1e8, "pct_chg": 0.99, "turnover": 1.2},
        ]
    )
    # After 2.00 RMB cash dividend on 2026-11-23, all historical qfq prices shift down by 2.00
    post_div_bars = pd.DataFrame(
        [
            {"date": "2026-11-18", "open": 98.0, "high": 99.0, "low": 97.0, "close": 98.0, "volume": 1e6, "amount": 1e8, "pct_chg": 0.5, "turnover": 1.0},
            {"date": "2026-11-19", "open": 98.0, "high": 100.0, "low": 97.5, "close": 99.0, "volume": 1e6, "amount": 1e8, "pct_chg": 1.0, "turnover": 1.1},
            {"date": "2026-11-20", "open": 99.0, "high": 101.0, "low": 98.5, "close": 100.0, "volume": 1e6, "amount": 1e8, "pct_chg": 0.99, "turnover": 1.2},
            {"date": "2026-11-23", "open": 100.5, "high": 102.0, "low": 99.8, "close": 101.5, "volume": 1.2e6, "amount": 1.2e8, "pct_chg": 1.5, "turnover": 1.4},
        ]
    )

    state = {"ex_div_happened": False, "calls": []}

    def fake_fetch(code: str, start_dt: dt.date, end_dt: dt.date, adjust: str):
        state["calls"].append((start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d")))
        src = post_div_bars if state["ex_div_happened"] else pre_div_bars
        s_iso, e_iso = start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d")
        sub = src[(src["date"] >= s_iso) & (src["date"] <= e_iso)].reset_index(drop=True)
        return sub, "MockRemote"

    monkeypatch.setattr(adapter, "_fetch_stock_bars_remote", fake_fetch)

    # Step 1: Initial cache before ex-dividend
    df_init = adapter.get_daily_bars("600036", "2026-11-18", "2026-11-20", adjust="qfq")
    assert float(df_init.loc[df_init["date"] == "2026-11-18", "close"].iloc[0]) == 100.0

    # Step 2: Ex-dividend occurs on 2026-11-23; incremental query must detect overlap mismatch on 2026-11-20
    state["ex_div_happened"] = True
    state["calls"].clear()
    df_after = adapter.get_daily_bars("600036", "2026-11-18", "2026-11-23", adjust="qfq")

    # First call is incremental overlap (2026-11-20 ~ 2026-11-23), second call is full refetch (2026-11-18 ~ 2026-11-23)
    assert state["calls"] == [("2026-11-20", "2026-11-23"), ("2026-11-18", "2026-11-23")]
    assert "full_re_adj" in adapter.last_fetch_meta["source"]
    # Verify historical cached bar 2026-11-18 was overwritten with new qfq close 98.0!
    assert float(df_after.loc[df_after["date"] == "2026-11-18", "close"].iloc[0]) == 98.0
    assert float(df_after.loc[df_after["date"] == "2026-11-23", "close"].iloc[0]) == 101.5


def test_intraday_pre_1505_ephemeral_not_polluting_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """2. 盘中防污染验证：交易日 15:05 前返回当日实时日线但不永久固化，15:05 收盘后再次查询刷新为真实收盘价并固化。"""
    import datetime as dt
    import pandas as pd

    clock = {"now": dt.datetime(2026, 12, 8, 10, 30, 0)}  # Tuesday 10:30 AM (intraday)
    storage = LocalStorage(db_path=tmp_path / "test_intraday.db")
    adapter = AShareAdapter(
        storage=storage,
        enable_throttle=False,
        now_fn=lambda: clock["now"],
    )

    quote_state = {"today_close": 55.80}  # 10:30 AM intraday price

    def fake_fetch(code: str, start_dt: dt.date, end_dt: dt.date, adjust: str):
        bars = pd.DataFrame(
            [
                {"date": "2026-12-07", "open": 54.0, "high": 55.0, "low": 53.8, "close": 54.50, "volume": 1e6, "amount": 5.4e7, "pct_chg": 1.0, "turnover": 1.2},
                {"date": "2026-12-08", "open": 54.6, "high": 56.2, "low": 54.4, "close": quote_state["today_close"], "volume": 6e5, "amount": 3.3e7, "pct_chg": 2.38, "turnover": 0.7},
            ]
        )
        s_iso, e_iso = start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d")
        return bars[(bars["date"] >= s_iso) & (bars["date"] <= e_iso)].reset_index(drop=True), "MockLive"

    monkeypatch.setattr(adapter, "_fetch_stock_bars_remote", fake_fetch)

    # 1. Query at 10:30 AM (pre-15:05): caller receives today's intraday bar (55.80), but SQLite only persists up to 2026-12-07
    df_morning = adapter.get_daily_bars("000001", "2026-12-07", "2026-12-08", adjust="qfq")
    assert len(df_morning) == 2
    assert float(df_morning.iloc[-1]["close"]) == 55.80
    assert adapter.last_fetch_meta["intraday_ephemeral"] is True

    _, max_persisted_date, cnt_persisted = storage.get_cached_date_bounds("CN", "000001", "STOCK", "qfq")
    assert cnt_persisted == 1
    assert max_persisted_date == "2026-12-07"  # 2026-12-08 NOT permanently persisted!

    # 2. Market closes: 15:30 PM, true settled close is 53.20
    clock["now"] = dt.datetime(2026, 12, 8, 15, 30, 0)
    quote_state["today_close"] = 53.20

    df_post_close = adapter.get_daily_bars("000001", "2026-12-07", "2026-12-08", adjust="qfq")
    assert len(df_post_close) == 2
    assert float(df_post_close.iloc[-1]["close"]) == 53.20  # Refreshed to true closing price!

    _, max_persisted_after, cnt_after = storage.get_cached_date_bounds("CN", "000001", "STOCK", "qfq")
    assert cnt_after == 2
    assert max_persisted_after == "2026-12-08"  # Now permanently persisted

    # 3. Subsequent query at 16:00 PM hits SQLite cache directly
    df_cached = adapter.get_daily_bars("000001", "2026-12-07", "2026-12-08", adjust="qfq")
    assert adapter.last_fetch_meta["cache_hit"] is True
    assert float(df_cached.iloc[-1]["close"]) == 53.20


def run_cli_acceptance_demo() -> None:
    """Run live acceptance verification against project's persistent SQLite DB and print report."""
    print("=" * 76)
    print("AlphaGuard Phase 1 验收实测：双标的拉取 + 二次命中 SQLite 缓存 + 增量同步")
    print("=" * 76)
    storage = LocalStorage()
    adapter = AShareAdapter(storage=storage)

    # Clear test symbols first so acceptance always demonstrates cold -> warm -> incremental cleanly
    for code in ("600519", "300750"):
        storage.clear_symbol_bars("CN", code, asset_type="STOCK", adjust="qfq")

    for code, label in [("600519", "贵州茅台 (沪市主板)"), ("300750", "宁德时代 (深市创业板)")]:
        print(f"\n>>> 标的: {code} - {label}")
        t0 = time.perf_counter()
        df_cold = adapter.get_daily_bars(code, "2026-10-01", "2026-11-25", adjust="qfq")
        ms_cold = (time.perf_counter() - t0) * 1000
        print(
            f"  [1] 首次拉取 (2026-10-01 ~ 2026-11-25): 行数={len(df_cold)}, "
            f"耗时={ms_cold:.1f}ms, meta={adapter.last_fetch_meta}"
        )

        t1 = time.perf_counter()
        df_warm = adapter.get_daily_bars(code, "2026-10-01", "2026-11-25", adjust="qfq")
        ms_warm = (time.perf_counter() - t1) * 1000
        print(
            f"  [2] 二次读取 (本地缓存命中验证):        行数={len(df_warm)}, "
            f"耗时={ms_warm:.2f}ms, meta={adapter.last_fetch_meta}"
        )

        t2 = time.perf_counter()
        df_inc = adapter.get_daily_bars(code, "2026-10-01", "2026-12-08", adjust="qfq")
        ms_inc = (time.perf_counter() - t2) * 1000
        print(
            f"  [3] 增量扩展至 2026-12-08 (仅拉新增日): 总行数={len(df_inc)}, "
            f"耗时={ms_inc:.1f}ms, meta={adapter.last_fetch_meta}"
        )
        print("  最新 3 个交易日标准 OHLCV 数据:")
        print(df_inc.tail(3).to_string(index=False))

    print("\n>>> 数据库缓存统计快照:")
    for k, v in storage.get_cache_stats().items():
        print(f"  - {k}: {v}")
    print("=" * 76)


if __name__ == "__main__":
    run_cli_acceptance_demo()
