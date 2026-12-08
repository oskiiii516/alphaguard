"""Supplementary probe for AKShare 1.20.75 non-push2 interfaces & exact interface_info."""

from __future__ import annotations

import datetime as dt

import akshare as ak
import baostock as bs


def main() -> None:
    for fn_name in [
        "stock_zh_a_hist_em",
        "stock_zh_a_hist_tx",
        "index_zh_daily_em",
        "index_zh_daily_tx",
        "stock_zh_a_spot",
        "stock_zh_a_spot_sina",
    ]:
        print(f"\n=== Checking {fn_name}: exists={hasattr(ak, fn_name)} ===")
        if hasattr(ak, "interface_info") and hasattr(ak, fn_name):
            try:
                print(ak.interface_info(fn_name))
            except Exception as e:
                print("interface_info err:", e)

    # Check index functions available in akshare
    idx_funcs = [k for k in dir(ak) if "index" in k and ("daily" in k or "zh" in k)]
    print("\nAvailable index functions sample:", idx_funcs[:25])

    spot_funcs = [k for k in dir(ak) if "spot" in k and "zh_a" in k]
    print("Available zh_a spot functions:", spot_funcs)

    end_str = dt.date.today().strftime("%Y%m%d")
    start_str = (dt.date.today() - dt.timedelta(days=20)).strftime("%Y%m%d")

    # Test non-EastMoney index daily (TX / Sina / Baostock)
    for idx_fn in ["stock_zh_index_daily_tx", "stock_zh_index_daily", "index_zh_a_hist_min_em"]:
        if hasattr(ak, idx_fn) and "em" not in idx_fn:
            try:
                print(f"\n--- Testing {idx_fn}(sh000300) ---")
                df = getattr(ak, idx_fn)(symbol="sh000300")
                print("Columns:", list(df.columns))
                print(df.tail(3).to_string())
            except Exception as e:
                print(f"{idx_fn} failed:", repr(e))

    # Test Sina spot if available
    if hasattr(ak, "stock_zh_a_spot"):
        try:
            print("\n--- Testing ak.stock_zh_a_spot (Sina) ---")
            df_s = ak.stock_zh_a_spot()
            print("Columns:", list(df_s.columns), "rows:", len(df_s))
            print(df_s.head(3).to_string())
        except Exception as e:
            print("stock_zh_a_spot failed:", repr(e))

    # Test Baostock index daily (sh.000300)
    lg = bs.login()
    try:
        rs = bs.query_history_k_data_plus(
            "sh.000300",
            "date,code,open,high,low,close,volume,amount,pctChg",
            start_date=(dt.date.today() - dt.timedelta(days=20)).strftime("%Y-%m-%d"),
            end_date=dt.date.today().strftime("%Y-%m-%d"),
            frequency="d",
        )
        rows = []
        while rs.error_code == "0" and rs.next():
            rows.append(rs.get_row_data())
        print("\n--- Baostock sh.000300 index rows:", len(rows), "fields:", rs.fields)
        for r in rows[-3:]:
            print(" ", r)
    finally:
        bs.logout()


if __name__ == "__main__":
    main()
