"""Phase 4 unit & closed-loop tests: HardScreener, StockNewsFetcher, OpenAI LLM JSON parser, and SQLite cache."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.ai_radar.analyzer import (
    AIRadarAnalyzer,
    HardScreener,
    parse_and_validate_radar_json,
)
from core.ai_radar.news_fetcher import StockNewsFetcher, StockRadarContext
from core.data.cn_ashare import AShareAdapter
from core.data.storage import LocalStorage
from core.strategy.base import StrategyRegistry


def test_hard_screener_excludes_st_delisting_bse_and_illiquid(tmp_path: Path) -> None:
    """Verify Stage 1 funnel eliminates ST/*ST, delisting, BSE, and low-turnover stocks."""
    storage = LocalStorage(db_path=tmp_path / "test_screener.db")
    screener = HardScreener(storage=storage)

    sample_uni = pd.DataFrame(
        [
            {"symbol": "600519", "name": "贵州茅台", "latest_price": 1502.0, "pct_chg": 1.2, "amount": 6.1e9, "turnover": 0.35},
            {"symbol": "000999", "name": "*ST样本", "latest_price": 4.2, "pct_chg": 4.9, "amount": 2.0e8, "turnover": 5.0},
            {"symbol": "600888", "name": "某某退", "latest_price": 0.8, "pct_chg": -9.0, "amount": 1.5e8, "turnover": 8.0},
            {"symbol": "830799", "name": "北交样本", "latest_price": 15.0, "pct_chg": 3.0, "amount": 3.0e8, "turnover": 6.0},
            {"symbol": "002111", "name": "低流动性股", "latest_price": 8.5, "pct_chg": 0.5, "amount": 1.2e7, "turnover": 0.2},
        ]
    )
    filtered = screener.filter_universe(sample_uni, min_daily_amount=50_000_000.0, exclude_bse=True)
    assert list(filtered["symbol"]) == ["600519"]


def test_llm_json_parser_resilience_and_anti_averaging_down() -> None:
    """Verify fenced/dirty JSON extraction, risk_level normalization, and forbidden phrase scrubbing."""
    dirty_llm_reply = """
    好的，以下是排雷分析结果：
    ```json
    {
      "catalyst_summary": "公司近期连续大额回购注销股份，固态电池研发推进。",
      "risk_flags": "行业价格战, 利润增速放缓, ",
      "risk_level": "medium",
      "discipline_suggestion": "若跌破支撑切勿盲目补仓或摊低成本，严格按20日线防守",
    }
    ```
    """
    parsed = parse_and_validate_radar_json(dirty_llm_reply)
    assert parsed.risk_level == "MEDIUM"
    assert parsed.risk_flags == ["行业价格战", "利润增速放缓"]
    assert "补仓" not in parsed.discipline_suggestion
    assert "摊低成本" not in parsed.discipline_suggestion
    assert "不构成投资建议" in parsed.discipline_suggestion


def test_openai_sdk_flow_graceful_partial_failure_and_sqlite_cache_hit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify OpenAI SDK JSON flow, partial news failure resilience, and 2nd-read SQLite cache hit."""
    storage = LocalStorage(db_path=tmp_path / "test_radar_cache.db")
    fetcher = StockNewsFetcher(timeout_sec=5.0)

    # Simulate news endpoint failing while CNINFO announcement & financial abstract succeed
    monkeypatch.setattr(fetcher, "_fetch_news", lambda code, ref_dt: ([], "模拟东财新闻超时降级"))
    monkeypatch.setattr(
        fetcher,
        "_fetch_announcements",
        lambda code, ref_dt: (
            [{"date": "2026-12-05", "title": "关于控股股东计划减持公司股份的预披露公告", "stock_name": "测试科技"}],
            None,
        ),
    )
    monkeypatch.setattr(
        fetcher,
        "_fetch_financial_abstract",
        lambda code: (
            {
                "report_period": "20260930",
                "revenue_yi": 52.4,
                "net_profit_yi": -1.35,
                "deduct_profit_yi": -1.80,
                "net_profit_yoy_pct": -145.0,
                "net_profit_yoy_str": "-145.00%",
                "roe_pct": -3.2,
                "debt_ratio_pct": 68.5,
                "goodwill_to_equity_pct": 12.0,
            },
            None,
        ),
    )

    monkeypatch.setenv("LLM_API_KEY", "sk-unit-test-valid-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")

    analyzer = AIRadarAnalyzer(storage=storage, fetcher=fetcher, allow_rule_fallback=False)
    llm_call_counter = {"count": 0}

    class FakeOpenAIClient:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        def _create(self, **kwargs):
            llm_call_counter["count"] += 1
            user_msg = kwargs["messages"][1]["content"]
            # Ensure real announcement & financial numbers were injected into prompt
            assert "关于控股股东计划减持公司股份的预披露公告" in user_msg
            assert "-1.8" in user_msg
            payload = json.dumps(
                {
                    "catalyst_summary": "短期技术超跌反弹，缺乏基本面业绩支撑。",
                    "risk_flags": ["控股股东计划减持", "三季报扣非净利润亏损"],
                    "risk_level": "HIGH",
                    "discipline_suggestion": "存在大股东减持与业绩亏损双重雷区，建议规避或严格轻仓设防。（不构成投资建议）",
                },
                ensure_ascii=False,
            )
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=payload))])

    import core.ai_radar.analyzer as analyzer_mod

    monkeypatch.setattr(analyzer_mod, "OpenAI", FakeOpenAIClient)

    # 1st query: invokes OpenAI SDK and caches structured JSON report into SQLite
    rep1 = analyzer.analyze_stock("300999", name="测试科技", scan_date="2026-12-08")
    assert rep1.cache_hit is False
    assert rep1.risk_level == "HIGH"
    assert "🔴" in rep1.risk_light
    assert "控股股东计划减持" in rep1.risk_flags
    assert llm_call_counter["count"] == 1
    assert any("超时降级" in w for w in rep1.warnings)

    # 2nd query on identical (scan_date, symbol): 100% hits SQLite cache without calling LLM again!
    rep2 = analyzer.analyze_stock("300999", name="测试科技", scan_date="2026-12-08")
    assert rep2.cache_hit is True
    assert rep2.risk_level == "HIGH"
    assert rep2.catalyst_summary == rep1.catalyst_summary
    assert llm_call_counter["count"] == 1


def run_live_closed_loop_acceptance() -> None:
    """Real A-share closed-loop acceptance: Hard Screener -> Live News/Notice/Financials -> Risk Radar -> Cache Hit."""
    print("=" * 82)
    print("AlphaGuard Phase 4 真实闭环验收：硬指标初筛 -> 真实新闻公告抓取 -> 结构化排雷 -> 二次命中缓存")
    print("=" * 82)

    storage = LocalStorage()
    adapter = AShareAdapter(storage=storage)
    screener = HardScreener(adapter=adapter, storage=storage)
    analyzer = AIRadarAnalyzer(storage=storage)
    strategy = StrategyRegistry.create("ma_trend")

    # Clear today's radar cache so 1st run demonstrates cold fetch & 2nd run proves SQLite cache hit
    with storage.connect() as conn:
        conn.execute("DELETE FROM ai_radar_cache")

    print("\n[Stage 1] 正在从全市场实时池剔除 ST/退市/低成交额标的，并按策略 `ma_trend` 筛选 Top 3 候选股...")
    t0 = time.perf_counter()
    candidates = screener.screen(strategy=strategy, top_n=3, pre_pool_limit=25, require_buy_signal=True)
    if not candidates:
        candidates = screener.screen(strategy=strategy, top_n=3, pre_pool_limit=20, require_buy_signal=False)
    print(f"  初筛耗时: {(time.perf_counter() - t0):.2f}s | 选出候选股 ({len(candidates)} 只):")
    for idx, c in enumerate(candidates, 1):
        print(
            f"    {idx}. {c.name}({c.symbol}) | 日期={c.date} | 收盘={c.close:.2f} ({c.pct_chg:+.2f}%) | "
            f"成交额={c.amount/1e8:.2f}亿 | 换手={c.turnover:.2f}% | 得分={c.score:.2f} | 信号={c.signal_reason}"
        )

    print("\n[Stage 2 - 首次排雷] 抓取真实巨潮公告 + 东财近7天新闻 + 2026最新财报摘要并生成结构化排雷 JSON...")
    for c in candidates:
        t_a = time.perf_counter()
        rep = analyzer.analyze_stock(
            symbol=c.symbol,
            name=c.name,
            scan_date=c.date,
            latest_price=c.close,
            pct_chg=c.pct_chg,
            turnover=c.turnover,
            strategy_reason=c.signal_reason,
        )
        ms = (time.perf_counter() - t_a) * 1000
        print(f"\n  >>> {rep.risk_light} | {rep.name} ({rep.symbol}) [首次耗时: {ms:.1f}ms | cache_hit={rep.cache_hit}]")
        payload_preview = {
            "catalyst_summary": rep.catalyst_summary,
            "risk_flags": rep.risk_flags,
            "risk_level": rep.risk_level,
            "discipline_suggestion": rep.discipline_suggestion,
        }
        print("  严格 JSON 输出:")
        print("  " + json.dumps(payload_preview, ensure_ascii=False, indent=2).replace("\n", "\n  "))

    print("\n[Stage 3 - 二次查询缓存命中验证] 对上述候选股再次调用 analyze_stock...")
    for c in candidates:
        t_b = time.perf_counter()
        rep_cached = analyzer.analyze_stock(symbol=c.symbol, name=c.name, scan_date=c.date)
        ms_cached = (time.perf_counter() - t_b) * 1000
        print(
            f"  -> {rep_cached.name}({rep_cached.symbol}): cache_hit={rep_cached.cache_hit}, "
            f"耗时={ms_cached:.2f}ms, 风险灯={rep_cached.risk_light}"
        )
    print("=" * 82)


if __name__ == "__main__":
    run_live_closed_loop_acceptance()
