"""Phase 1 mandatory API probe script: inspect real AKShare & Baostock schemas."""

from __future__ import annotations

import datetime as dt
import traceback

import akshare as ak
import baostock as bs


def probe_akshare() -> None:
    print("=" * 70)
    print(f"[PROBE] AKShare version: {ak.__version__}")
    end_str = dt.date.today().strftime("%Y%m%d")
    start_str = (dt.date.today() - dt.timedelta(days=30)).strftime("%Y%m%d")

    # 1. Individual stock daily bars (EastMoney hist)
    try:
        print("\n--- 1. Testing ak.stock_zh_a_hist (600519, qfq) ---")
        df_hist = ak.stock_zh_a_hist(
            symbol="600519",
            period="daily",
            start_date=start_str,
            end_date=end_str,
            adjust="qfq",
        )
        print("Columns:", list(df_hist.columns))
        print(df_hist.head(3).to_string())
    except Exception as exc:
        print("ak.stock_zh_a_hist failed:", repr(exc))
        traceback.print_exc()

    # 2. Alternative Sina/Tencent daily bar API in case EastMoney throttles
    try:
        print("\n--- 2. Testing ak.stock_zh_a_daily / stock_zh_a_hist_tx (sh600519) ---")
        if hasattr(ak, "stock_zh_a_hist_tx"):
            df_tx = ak.stock_zh_a_hist_tx(
                symbol="sh600519",
                start_date=start_str,
                end_date=end_str,
                adjust="qfq",
            )
            print("stock_zh_a_hist_tx Columns:", list(df_tx.columns))
            print(df_tx.head(3).to_string())
    except Exception as exc:
        print("stock_zh_a_hist_tx failed:", repr(exc))

    # 3. Benchmark index daily bars (CSI 300: 000300 / sh000300)
    try:
        print("\n--- 3. Testing ak.stock_zh_index_daily_em (sh000300) ---")
        df_idx = ak.stock_zh_index_daily_em(
            symbol="sh000300", start_date=start_str, end_date=end_str
        )
        print("Columns:", list(df_idx.columns))
        print(df_idx.head(3).to_string())
    except Exception as exc:
        print("ak.stock_zh_index_daily_em failed:", repr(exc))

    # 4. A-share spot / stock list
    try:
        print("\n--- 4. Testing ak.stock_info_a_code_name ---")
        df_codes = ak.stock_info_a_code_name()
        print("Columns:", list(df_codes.columns), "Total rows:", len(df_codes))
        print(df_codes.head(3).to_string())
    except Exception as exc:
        print("ak.stock_info_a_code_name failed:", repr(exc))

    try:
        print("\n--- 5. Testing ak.stock_zh_a_spot_em ---")
        df_spot = ak.stock_zh_a_spot_em()
        print("Columns:", list(df_spot.columns), "Total rows:", len(df_spot))
        print(df_spot.head(3).to_string())
    except Exception as exc:
        print("ak.stock_zh_a_spot_em failed:", repr(exc))


def probe_baostock() -> None:
    print("\n" + "=" * 70)
    print("[PROBE] Baostock fallback check")
    end_str = dt.date.today().strftime("%Y-%m-%d")
    start_str = (dt.date.today() - dt.timedelta(days=30)).strftime("%Y-%m-%d")
    lg = bs.login()
    print(f"login respond error_code:{lg.error_code}, error_msg:{lg.error_msg}")
    try:
        rs = bs.query_history_k_data_plus(
            "sh.600519",
            "date,code,open,high,low,close,volume,amount,turn,pctChg",
            start_date=start_str,
            end_date=end_str,
            frequency="d",
            adjustflag="2",  # 2: 前复权, 1: 后复权, 3: 不复权
        )
        print("query error_code:", rs.error_code, "fields:", rs.fields)
        rows = []
        while (rs.error_code == "0") and rs.next():
            rows.append(rs.get_row_data())
        print(f"Fetched {len(rows)} rows. First 3 rows:")
        for r in rows[:3]:
            print(" ", r)
    finally:
        bs.logout()


if __name__ == "__main__":
    probe_akshare()
    probe_baostock()
