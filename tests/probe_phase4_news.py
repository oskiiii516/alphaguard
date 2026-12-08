"""Phase 4 mandatory API probe: inspect AKShare 1.20.75 news, announcements, and financial summary schemas."""

from __future__ import annotations

import datetime as dt
import os

import akshare as ak


def main() -> None:
    print("=" * 72)
    print(f"[PROBE PHASE 4] AKShare version: {ak.__version__}")

    news_candidates = [k for k in dir(ak) if "news" in k and ("stock" in k or "em" in k or "cls" in k)]
    notice_candidates = [k for k in dir(ak) if ("notice" in k or "disclosure" in k) and "stock" in k]
    fin_candidates = [k for k in dir(ak) if ("financial_abstract" in k or "yjyg" in k or "individual_info" in k)]
    print("News functions:", news_candidates)
    print("Notice/Disclosure functions:", notice_candidates)
    print("Financial/Forecast functions:", fin_candidates[:20])

    end_d = dt.date.today().strftime("%Y%m%d")
    start_d = (dt.date.today() - dt.timedelta(days=14)).strftime("%Y%m%d")

    # 1. Test individual stock news
    if hasattr(ak, "stock_news_em"):
        try:
            print("\n--- 1. Testing ak.stock_news_em(symbol='300750') ---")
            df_news = ak.stock_news_em(symbol="300750")
            print("Columns:", list(df_news.columns), "rows:", len(df_news))
            print(df_news.head(3).to_string())
        except Exception as e:
            print("stock_news_em failed:", repr(e))

    # 2. Test CNINFO statutory company announcements (巨潮资讯官方公告)
    if hasattr(ak, "stock_zh_a_disclosure_report_cninfo"):
        try:
            print("\n--- 2. Testing ak.stock_zh_a_disclosure_report_cninfo('300750') ---")
            df_cninfo = ak.stock_zh_a_disclosure_report_cninfo(
                symbol="300750",
                market="沪深京",
                start_date=start_d,
                end_date=end_d,
            )
            print("Columns:", list(df_cninfo.columns), "rows:", len(df_cninfo))
            print(df_cninfo.head(3).to_string())
        except Exception as e:
            print("stock_zh_a_disclosure_report_cninfo failed:", repr(e))

    # 3. Test financial abstract (THS / Sina)
    for fn in ["stock_financial_abstract_ths", "stock_financial_abstract"]:
        if hasattr(ak, fn):
            try:
                print(f"\n--- 3. Testing ak.{fn}(symbol='300750') ---")
                df_fin = getattr(ak, fn)(symbol="300750")
                print("Columns:", list(df_fin.columns), "rows:", len(df_fin))
                print(df_fin.head(3).to_string())
                print("Tail 2:")
                print(df_fin.tail(2).to_string())
                break
            except Exception as e:
                print(f"{fn} failed:", repr(e))

    # 4. Test earnings forecast (业绩预告)
    for fn in ["stock_yjyg_em"]:
        if hasattr(ak, fn):
            try:
                print(f"\n--- 4. interface_info({fn}) ---")
                if hasattr(ak, "interface_info"):
                    print(ak.interface_info(fn))
            except Exception as e:
                print(f"{fn} info err:", repr(e))

    # Check if .env or system env has LLM keys configured
    has_env_file = os.path.exists(".env")
    env_keys = [k for k in os.environ if any(x in k.upper() for x in ("API_KEY", "DEEPSEEK", "OPENAI", "GEMINI", "LLM_"))]
    print(f"\n[ENV CHECK] .env exists={has_env_file}, detected env key names={env_keys}")


if __name__ == "__main__":
    main()
