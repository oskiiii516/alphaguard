"""Fetch last-7-day stock news, CNINFO announcements, and financial summaries with graceful degradation."""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import akshare as ak
import pandas as pd

from core.config_loader import load_config

logger = logging.getLogger(__name__)


@dataclass
class StockRadarContext:
    """Real multi-source fundamental & sentiment context for a candidate stock."""

    symbol: str
    name: str
    as_of_date: str
    latest_price: float = 0.0
    pct_chg: float = 0.0
    turnover: float = 0.0
    strategy_reason: str = ""
    news_items: list[dict[str, str]] = field(default_factory=list)
    announcements: list[dict[str, str]] = field(default_factory=list)
    financial_summary: dict[str, Any] = field(default_factory=dict)
    keyword_hits: list[str] = field(default_factory=list)
    fetch_warnings: list[str] = field(default_factory=list)

    def to_prompt_text(self) -> str:
        """Assemble concise, structured prompt context for LLM risk radar analysis."""
        lines: list[str] = [
            f"【标的基本面与行情快照】",
            f"- 股票：{self.name} ({self.symbol}) | 评估日期：{self.as_of_date}",
            f"- 最新价：{self.latest_price:.2f} 元 | 当日涨跌幅：{self.pct_chg:+.2f}% | 换手率：{self.turnover:.2f}%",
        ]
        if self.strategy_reason:
            lines.append(f"- 技术初筛入选原因：{self.strategy_reason}")

        # Financial abstract section
        lines.append("\n【最新一期财务摘要】")
        if self.financial_summary:
            fs = self.financial_summary
            lines.append(
                f"- 最新财报期：{fs.get('report_period', '未知')} | "
                f"营业总收入：{fs.get('revenue_yi', '未知')} 亿元 | "
                f"归母净利润：{fs.get('net_profit_yi', '未知')} 亿元 "
                f"(同比 {fs.get('net_profit_yoy_str', '未知')}) | "
                f"扣非净利润：{fs.get('deduct_profit_yi', '未知')} 亿元"
            )
            lines.append(
                f"- ROE：{fs.get('roe_pct', '未知')}% | "
                f"资产负债率：{fs.get('debt_ratio_pct', '未知')}% | "
                f"商誉占净资产比：{fs.get('goodwill_to_equity_pct', '未知')}%"
            )
        else:
            lines.append("- （财务摘要接口暂未返回，请结合公告与新闻审慎评估）")

        # Statutory CNINFO announcements
        lines.append("\n【近期法定公司公告（巨潮资讯）】")
        if self.announcements:
            for idx, ann in enumerate(self.announcements, start=1):
                lines.append(f"{idx}. [{ann['date']}] {ann['title']}")
        else:
            lines.append("- 近7~14天无重大公司公告披露")

        # Recent news
        lines.append("\n【近期个股新闻资讯】")
        if self.news_items:
            for idx, nw in enumerate(self.news_items, start=1):
                snippet = nw.get("summary", "")
                snip_part = f" —— {snippet}" if snippet else ""
                lines.append(f"{idx}. [{nw['date']} | {nw.get('source', '')}] {nw['title']}{snip_part}")
        else:
            lines.append("- 近7天暂无重点个股新闻或新闻接口降级跳过")

        if self.keyword_hits:
            lines.append(f"\n【本地硬规则敏感词扫描命中】：{', '.join(self.keyword_hits)}")

        return "\n".join(lines)


class StockNewsFetcher:
    """Resilient fetcher pulling AKShare stock news, CNINFO notices, and financial abstracts."""

    def __init__(self, timeout_sec: float = 12.0) -> None:
        cfg = load_config().get("ai_radar", {})
        self.lookback_days = int(cfg.get("lookback_days", 7))
        self.max_news_items = int(cfg.get("max_news_items", 12))
        self.risk_keywords: list[str] = list(
            cfg.get(
                "risk_keywords",
                ["立案", "问询函", "警示函", "减持", "预亏", "下修", "解禁", "退市风险", "冻结", "违规担保"],
            )
        )
        self.timeout_sec = timeout_sec

    def _run_with_timeout(self, fn: Callable[[], Any], label: str) -> tuple[Any | None, str | None]:
        """Execute blocking AKShare call with thread timeout so hung sockets never freeze pipeline."""
        time.sleep(random.uniform(0.15, 0.45))
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(fn)
        try:
            result = future.result(timeout=self.timeout_sec)
            pool.shutdown(wait=False)
            return result, None
        except concurrent.futures.TimeoutError:
            pool.shutdown(wait=False, cancel_futures=True)
            msg = f"{label} 请求超时 (>{self.timeout_sec}s)，已优雅降级跳过"
            logger.warning(msg)
            return None, msg
        except Exception as exc:
            pool.shutdown(wait=False)
            msg = f"{label} 抓取异常 ({type(exc).__name__}: {exc})，已优雅降级跳过"
            logger.warning(msg)
            return None, msg

    def fetch_context(
        self,
        symbol: str,
        name: str = "",
        latest_price: float = 0.0,
        pct_chg: float = 0.0,
        turnover: float = 0.0,
        strategy_reason: str = "",
        as_of_date: str | None = None,
    ) -> StockRadarContext:
        """Gather news, announcements, and financial metrics for a single stock without crashing on partial failures."""
        code = "".join(ch for ch in str(symbol) if ch.isdigit())[-6:]
        ref_dt = dt.date.fromisoformat(as_of_date) if as_of_date else dt.date.today()
        ctx = StockRadarContext(
            symbol=code,
            name=name,
            as_of_date=ref_dt.strftime("%Y-%m-%d"),
            latest_price=latest_price,
            pct_chg=pct_chg,
            turnover=turnover,
            strategy_reason=strategy_reason,
        )

        # 1. Fetch CNINFO statutory company announcements (look back 14 days to ensure weekend/7-trading-day coverage)
        ann_items, ann_warn = self._fetch_announcements(code, ref_dt)
        ctx.announcements = ann_items
        if ann_warn:
            ctx.fetch_warnings.append(ann_warn)
        if not ctx.name and ann_items and ann_items[0].get("stock_name"):
            ctx.name = ann_items[0]["stock_name"]

        # 2. Fetch EastMoney stock news
        news_items, news_warn = self._fetch_news(code, ref_dt)
        ctx.news_items = news_items
        if news_warn:
            ctx.fetch_warnings.append(news_warn)

        # 3. Fetch Sina financial abstract
        fin_dict, fin_warn = self._fetch_financial_abstract(code)
        ctx.financial_summary = fin_dict
        if fin_warn:
            ctx.fetch_warnings.append(fin_warn)

        # 4. Scan titles & summaries against local risk keyword dictionary
        corpus_parts = [a["title"] for a in ctx.announcements] + [
            f"{n['title']} {n.get('summary', '')}" for n in ctx.news_items
        ]
        full_text = " | ".join(corpus_parts)
        hits = [kw for kw in self.risk_keywords if kw in full_text]
        ctx.keyword_hits = sorted(set(hits))

        return ctx

    def _fetch_announcements(
        self, code: str, ref_dt: dt.date
    ) -> tuple[list[dict[str, str]], str | None]:
        if not hasattr(ak, "stock_zh_a_disclosure_report_cninfo"):
            return [], "当前 AKShare 版本未提供 stock_zh_a_disclosure_report_cninfo"

        # Query 14 calendar days so 7 trading days around weekends/holidays are fully covered
        start_ymd = (ref_dt - dt.timedelta(days=max(self.lookback_days * 2, 14))).strftime("%Y%m%d")
        end_ymd = ref_dt.strftime("%Y%m%d")

        df, err = self._run_with_timeout(
            lambda: ak.stock_zh_a_disclosure_report_cninfo(
                symbol=code,
                market="沪深京",
                start_date=start_ymd,
                end_date=end_ymd,
            ),
            label=f"巨潮公告({code})",
        )
        if err or df is None or df.empty:
            return [], err

        items: list[dict[str, str]] = []
        for _, row in df.head(self.max_news_items).iterrows():
            pub_time = str(row.get("公告时间", ""))[:10]
            title = str(row.get("公告标题", "")).strip()
            sname = str(row.get("简称", "")).strip()
            if title:
                items.append({"date": pub_time, "title": title, "stock_name": sname})
        return items, None

    def _fetch_news(self, code: str, ref_dt: dt.date) -> tuple[list[dict[str, str]], str | None]:
        if not hasattr(ak, "stock_news_em"):
            return [], "当前 AKShare 版本未提供 stock_news_em"

        df, err = self._run_with_timeout(
            lambda: ak.stock_news_em(symbol=code),
            label=f"个股新闻({code})",
        )
        if err or df is None or df.empty:
            return [], err

        cutoff_iso = (ref_dt - dt.timedelta(days=self.lookback_days)).strftime("%Y-%m-%d")
        df_copy = df.copy()
        df_copy["_date_str"] = df_copy["发布时间"].astype(str).str.slice(0, 10)
        df_copy = df_copy.sort_values("_date_str", ascending=False)

        recent = df_copy[df_copy["_date_str"] >= cutoff_iso]
        selected = recent if len(recent) >= 2 else df_copy.head(5)

        items: list[dict[str, str]] = []
        for _, row in selected.head(max(self.max_news_items // 2, 6)).iterrows():
            title = str(row.get("新闻标题", "")).strip()
            content = str(row.get("新闻内容", "")).strip()
            if len(content) > 110:
                content = content[:110] + "..."
            items.append(
                {
                    "date": str(row.get("_date_str", "")),
                    "source": str(row.get("文章来源", "")).strip(),
                    "title": title,
                    "summary": content,
                }
            )
        return items, None

    def _fetch_financial_abstract(self, code: str) -> tuple[dict[str, Any], str | None]:
        if not hasattr(ak, "stock_financial_abstract"):
            return {}, "当前 AKShare 版本未提供 stock_financial_abstract"

        df, err = self._run_with_timeout(
            lambda: ak.stock_financial_abstract(symbol=code),
            label=f"财务摘要({code})",
        )
        if err or df is None or df.empty or len(df.columns) < 3:
            return {}, err

        date_cols = [c for c in df.columns if str(c).isdigit() and len(str(c)) == 8]
        if not date_cols:
            return {}, None

        latest_col = date_cols[0]
        yoy_col = f"{int(latest_col[:4]) - 1}{latest_col[4:]}"
        has_yoy = yoy_col in df.columns

        def _get_val(metric_name: str, col: str) -> float | None:
            sub = df[df["指标"] == metric_name]
            if sub.empty or col not in sub.columns:
                return None
            val = pd.to_numeric(sub.iloc[0][col], errors="coerce")
            return None if pd.isna(val) else float(val)

        net_profit = _get_val("归母净利润", latest_col)
        net_profit_prev = _get_val("归母净利润", yoy_col) if has_yoy else None
        deduct_profit = _get_val("扣非净利润", latest_col)
        revenue = _get_val("营业总收入", latest_col)
        equity = _get_val("股东权益合计(净资产)", latest_col)
        goodwill = _get_val("商誉", latest_col)
        roe = _get_val("净资产收益率(ROE)", latest_col)
        debt_ratio = _get_val("资产负债率", latest_col)

        yoy_pct: float | None = None
        yoy_str = "未知"
        if net_profit is not None and net_profit_prev is not None and abs(net_profit_prev) > 1e-6:
            yoy_pct = round(((net_profit - net_profit_prev) / abs(net_profit_prev)) * 100.0, 2)
            yoy_str = f"{yoy_pct:+.2f}%"

        goodwill_pct = (
            round((goodwill / equity) * 100.0, 2)
            if (goodwill is not None and equity is not None and equity > 0)
            else 0.0
        )

        return {
            "report_period": latest_col,
            "revenue_yi": round(revenue / 1e8, 2) if revenue is not None else None,
            "net_profit_yi": round(net_profit / 1e8, 2) if net_profit is not None else None,
            "deduct_profit_yi": round(deduct_profit / 1e8, 2) if deduct_profit is not None else None,
            "net_profit_yoy_pct": yoy_pct,
            "net_profit_yoy_str": yoy_str,
            "roe_pct": round(roe, 2) if roe is not None else None,
            "debt_ratio_pct": round(debt_ratio, 2) if debt_ratio is not None else None,
            "goodwill_to_equity_pct": goodwill_pct,
        }, None
