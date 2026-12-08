"""Two-stage engine: Stage 1 Hard Indicator Funnel + Stage 2 LLM Structured Risk Radar."""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Literal

import pandas as pd
from openai import OpenAI
from pydantic import BaseModel, Field, field_validator

from core.ai_radar.news_fetcher import StockNewsFetcher, StockRadarContext
from core.config_loader import load_config
from core.data.base import BaseMarketAdapter
from core.data.cn_ashare import AShareAdapter
from core.data.storage import LocalStorage
from core.discipline.rules import FORBIDDEN_AVERAGING_DOWN_TERMS, assert_no_forbidden_phrases
from core.notifier.push import PushNotifier
from core.strategy.base import BaseStrategy, StrategyRegistry

logger = logging.getLogger(__name__)

RiskLevelType = Literal["LOW", "MEDIUM", "HIGH"]

RISK_LIGHT_BADGE: dict[str, str] = {
    "LOW": "🟢 绿灯 (LOW)",
    "MEDIUM": "🟡 黄灯 (MEDIUM)",
    "HIGH": "🔴 红灯 (HIGH)",
}


class RadarLLMOutput(BaseModel):
    """Strict JSON Schema validator for LLM risk radar output."""

    catalyst_summary: str = Field(..., min_length=2)
    risk_flags: list[str] = Field(default_factory=lambda: ["无明显雷区"])
    risk_level: RiskLevelType = "MEDIUM"
    discipline_suggestion: str = Field(..., min_length=2)

    @field_validator("risk_level", mode="before")
    @classmethod
    def normalize_risk_level(cls, v: Any) -> str:
        raw = str(v or "MEDIUM").strip().upper()
        mapping = {
            "LOW": "LOW",
            "GREEN": "LOW",
            "低": "LOW",
            "低风险": "LOW",
            "MEDIUM": "MEDIUM",
            "MID": "MEDIUM",
            "YELLOW": "MEDIUM",
            "中": "MEDIUM",
            "中等": "MEDIUM",
            "中风险": "MEDIUM",
            "HIGH": "HIGH",
            "RED": "HIGH",
            "高": "HIGH",
            "高风险": "HIGH",
        }
        return mapping.get(raw, "MEDIUM")

    @field_validator("risk_flags", mode="before")
    @classmethod
    def normalize_risk_flags(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            parts = [p.strip() for p in re.split(r"[,，;；、]", v) if p.strip()]
            return parts or ["无明显雷区"]
        if isinstance(v, list):
            cleaned = [str(item).strip() for item in v if str(item).strip()]
            return cleaned or ["无明显雷区"]
        return ["无明显雷区"]

    @field_validator("discipline_suggestion", mode="after")
    @classmethod
    def scrub_forbidden_words(cls, v: str) -> str:
        text = v.strip()
        for bad in FORBIDDEN_AVERAGING_DOWN_TERMS:
            text = text.replace(bad, "逆势加码")
        if "不构成投资建议" not in text:
            text = text.rstrip("。.") + "。（注：客观风控观察要点，不构成投资建议）"
        return assert_no_forbidden_phrases(text)


@dataclass
class ScreenedCandidate:
    """Candidate stock passing Stage 1 hard liquidity/quality filters & strategy ranking."""

    symbol: str
    name: str
    date: str
    close: float
    pct_chg: float
    amount: float
    turnover: float
    signal: int
    score: float
    signal_reason: str


@dataclass
class RadarAnalysisResult:
    """Final persisted AI risk radar report with cache metadata."""

    scan_date: str
    market: str
    symbol: str
    name: str
    catalyst_summary: str
    risk_flags: list[str]
    risk_level: RiskLevelType
    discipline_suggestion: str
    model_name: str
    cache_hit: bool = False
    raw_context_summary: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def risk_light(self) -> str:
        return RISK_LIGHT_BADGE.get(self.risk_level, "🟡 黄灯 (MEDIUM)")


def parse_and_validate_radar_json(raw_text: str) -> RadarLLMOutput:
    """Extract and validate strict JSON from raw LLM output with resilient cleanup."""
    if not raw_text or not raw_text.strip():
        raise ValueError("LLM 返回内容为空")

    cleaned = raw_text.strip()
    # Strip ```json ... ``` markdown fences if present
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    else:
        brace_match = re.search(r"(\{.*\})", cleaned, flags=re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(1).strip()

    # Remove trailing commas before closing brackets/braces
    cleaned = re.sub(r",\s*([\]}])", r"\1", cleaned)
    parsed_dict = json.loads(cleaned)
    return RadarLLMOutput.model_validate(parsed_dict)


# ==============================================================================
# Stage 1: Hard Indicator Funnel Screener
# ==============================================================================
class HardScreener:
    """Filters out ST/delisting/illiquid stocks and ranks Top-N candidates via pluggable strategy."""

    def __init__(
        self,
        adapter: BaseMarketAdapter | None = None,
        storage: LocalStorage | None = None,
    ) -> None:
        self.storage = storage or LocalStorage()
        self.adapter = adapter or AShareAdapter(storage=self.storage)
        cfg = load_config().get("screener", {})
        self.exclude_st = bool(cfg.get("exclude_st", True))
        self.exclude_delisting = bool(cfg.get("exclude_delisting", True))
        self.exclude_bse = bool(cfg.get("exclude_bse", True))
        self.min_daily_amount = float(cfg.get("min_daily_amount", 50_000_000.0))
        self.default_top_n = int(cfg.get("top_n_candidates", 8))

    def filter_universe(
        self,
        universe_df: pd.DataFrame,
        min_daily_amount: float | None = None,
        exclude_bse: bool | None = None,
    ) -> pd.DataFrame:
        """Apply hard risk exclusions (ST, *ST, delisting, low liquidity, suspended)."""
        if universe_df.empty:
            return universe_df

        df = universe_df.copy()
        df["symbol"] = df["symbol"].astype(str).str.zfill(6)
        df["name"] = df["name"].astype(str).str.strip()

        if self.exclude_st:
            df = df[~df["name"].str.upper().str.contains("ST", na=False)]
        if self.exclude_delisting:
            df = df[~df["name"].str.contains("退", na=False)]

        use_excl_bse = self.exclude_bse if exclude_bse is None else exclude_bse
        if use_excl_bse:
            df = df[~df["symbol"].str.startswith(("4", "8", "92"))]

        min_amt = self.min_daily_amount if min_daily_amount is None else float(min_daily_amount)
        if "amount" in df.columns and (df["amount"] > 0).any():
            df = df[df["amount"] >= min_amt]
        if "latest_price" in df.columns and (df["latest_price"] > 0).any():
            df = df[df["latest_price"] > 0]

        return df.reset_index(drop=True)

    def screen(
        self,
        strategy: BaseStrategy,
        top_n: int | None = None,
        custom_symbols: list[str] | None = None,
        pre_pool_limit: int = 35,
        min_daily_amount: float | None = None,
        require_buy_signal: bool = True,
        as_of_date: str | None = None,
    ) -> list[ScreenedCandidate]:
        """Run Stage 1 hard funnel + strategy signal evaluation to output Top-N candidates."""
        limit_n = top_n or self.default_top_n
        end_dt = dt.date.fromisoformat(as_of_date) if as_of_date else dt.date.today()
        start_dt = end_dt - dt.timedelta(days=130)
        start_iso = start_dt.strftime("%Y-%m-%d")
        end_iso = end_dt.strftime("%Y-%m-%d")

        uni_df = self.adapter.get_stock_list(force_refresh=False)
        name_map: dict[str, str] = {}
        if not uni_df.empty:
            name_map = dict(zip(uni_df["symbol"].astype(str).str.zfill(6), uni_df["name"].astype(str)))

        if custom_symbols:
            norm_syms = [self.adapter.normalize_symbol(s) for s in custom_symbols]
            sub_rows = []
            for s in norm_syms:
                sname = name_map.get(s, "")
                if self.exclude_st and "ST" in sname.upper():
                    continue
                if self.exclude_delisting and "退" in sname:
                    continue
                sub_rows.append({"symbol": s, "name": sname, "amount": 1e9, "latest_price": 10.0})
            pool_df = pd.DataFrame(sub_rows)
        else:
            filtered = self.filter_universe(uni_df, min_daily_amount=min_daily_amount)
            # Pre-focus on active, non-limit-locked liquid stocks so full-market scan completes fast & safely
            active = filtered[
                (filtered["pct_chg"] > 0.0) & (filtered["pct_chg"] < 9.5)
            ].copy()
            if len(active) < limit_n * 2:
                active = filtered.copy()
            active = active.sort_values(by=["amount", "turnover"], ascending=[False, False])
            pool_df = active.head(max(pre_pool_limit, limit_n * 3)).reset_index(drop=True)

        min_amt = self.min_daily_amount if min_daily_amount is None else float(min_daily_amount)
        matched: list[ScreenedCandidate] = []
        fallback_scored: list[ScreenedCandidate] = []

        for _, row in pool_df.iterrows():
            sym = str(row["symbol"]).zfill(6)
            sname = str(row.get("name", "") or name_map.get(sym, ""))
            try:
                bars = self.adapter.get_daily_bars(sym, start_date=start_iso, end_date=end_iso, adjust="qfq")
                if bars.empty or len(bars) < 22:
                    continue
                last_amt = float(bars["amount"].tail(5).mean())
                if last_amt < min_amt:
                    continue

                sig_df = strategy.generate_signals(bars)
                last_row = sig_df.iloc[-1]
                sig_val = int(last_row.get("signal", 0) or 0)
                score_val = float(last_row.get("score", 0.0) or 0.0)
                reason_val = str(last_row.get("signal_reason", "") or "")

                cand = ScreenedCandidate(
                    symbol=sym,
                    name=sname,
                    date=str(last_row["date"]),
                    close=float(last_row["close"]),
                    pct_chg=float(last_row["pct_chg"]),
                    amount=float(last_row["amount"]),
                    turnover=float(last_row["turnover"]),
                    signal=sig_val,
                    score=score_val,
                    signal_reason=reason_val or ("策略买入信号触发" if sig_val == 1 else "趋势综合评分前列"),
                )
                if sig_val == 1:
                    matched.append(cand)
                elif sig_val >= 0:
                    fallback_scored.append(cand)
            except Exception as exc:
                logger.warning("初筛扫描跳过 %s: %s", sym, exc)

        matched.sort(key=lambda c: c.score, reverse=True)
        if matched or require_buy_signal:
            if matched:
                return matched[:limit_n]
            if not require_buy_signal:
                fallback_scored.sort(key=lambda c: c.score, reverse=True)
                return fallback_scored[:limit_n]
            return []

        fallback_scored.sort(key=lambda c: c.score, reverse=True)
        return fallback_scored[:limit_n]


# ==============================================================================
# Stage 2: OpenAI-Compatible LLM Risk Radar Analyzer + SQLite Cache
# ==============================================================================
SYSTEM_PROMPT = """你是一名严谨、客观、反人性的 A 股买方风控与舆情排雷分析师。
请根据用户提供的个股【最新一期财务摘要】、【近期巨潮法定公司公告】与【近期新闻资讯】，对该候选标的进行深度排雷评估。

你必须且只能输出一个严格合法的 JSON 对象（不要输出任何 Markdown 代码块标记或额外解释），包含以下 4 个字段：
{
  "catalyst_summary": "1~2句话客观概括当前核心题材、业绩亮点或资金关注催化逻辑（若无明确催化请如实写明）",
  "risk_flags": ["排雷标签数组，例如：大股东减持、监管问询/立案、业绩预亏或增速下滑、高负债/高商誉、解禁压力、高位纯情绪炒作；若基本面稳健且无负面公告则填：无明显雷区"],
  "risk_level": "只能取 LOW 或 MEDIUM 或 HIGH 之一（存在立案/问询/退市风险/大幅预亏/大额减持填 HIGH；存在利润增速承压/中度负债/行业分歧填 MEDIUM；财务健康且无负面舆情填 LOW）",
  "discipline_suggestion": "结合该股波动与基本面特征给出客观观察与止损设防要点（严禁推荐买入，严禁出现'补仓'或'摊低成本'字眼，并在末尾声明不构成投资建议）"
}"""


class AIRadarAnalyzer:
    """Calls OpenAI-compatible LLM endpoint to generate structured JSON risk reports with SQLite caching."""

    def __init__(
        self,
        storage: LocalStorage | None = None,
        fetcher: StockNewsFetcher | None = None,
        allow_rule_fallback: bool = True,
    ) -> None:
        self.storage = storage or LocalStorage()
        self.fetcher = fetcher or StockNewsFetcher()
        self.allow_rule_fallback = allow_rule_fallback

        cfg = load_config().get("ai_radar", {})
        self.temperature = float(cfg.get("temperature", 0.1))

        self.base_url = (
            os.getenv("LLM_BASE_URL") or os.getenv("BASE_URL") or "https://api.deepseek.com/v1"
        ).strip()
        self.api_key = (
            os.getenv("LLM_API_KEY") or os.getenv("API_KEY") or os.getenv("OPENAI_API_KEY") or ""
        ).strip()
        self.model_name = (
            os.getenv("LLM_MODEL")
            or os.getenv("LLM_MODEL_NAME")
            or os.getenv("MODEL_NAME")
            or "deepseek-chat"
        ).strip()

    def has_valid_llm_key(self) -> bool:
        placeholders = {"", "your_llm_api_key_here", "sk-xxx", "none", "null"}
        return self.api_key.lower() not in placeholders

    # ------------------------------------------------------------------
    # SQLite Cache Lookup & Persistence
    # ------------------------------------------------------------------
    def get_cached_report(
        self, symbol: str, scan_date: str, market: str = "CN"
    ) -> RadarAnalysisResult | None:
        with self.storage.connect() as conn:
            row = conn.execute(
                """
                SELECT scan_date, market, symbol, name, catalyst_summary,
                       risk_flags_json, risk_level, discipline_suggestion,
                       raw_context_summary, model_name
                FROM ai_radar_cache
                WHERE scan_date = ? AND market = ? AND symbol = ?
                """,
                (scan_date, market, symbol),
            ).fetchone()
        if not row:
            return None

        flags = json.loads(row["risk_flags_json"] or '["无明显雷区"]')
        return RadarAnalysisResult(
            scan_date=str(row["scan_date"]),
            market=str(row["market"]),
            symbol=str(row["symbol"]),
            name=str(row["name"]),
            catalyst_summary=str(row["catalyst_summary"]),
            risk_flags=flags,
            risk_level=row["risk_level"],
            discipline_suggestion=str(row["discipline_suggestion"]),
            model_name=str(row["model_name"]),
            cache_hit=True,
            raw_context_summary=str(row["raw_context_summary"] or ""),
        )

    def save_report_to_cache(self, report: RadarAnalysisResult) -> None:
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        flags_json = json.dumps(report.risk_flags, ensure_ascii=False)
        with self.storage.connect() as conn:
            conn.execute(
                """
                INSERT INTO ai_radar_cache (
                    scan_date, market, symbol, name, catalyst_summary,
                    risk_flags_json, risk_level, discipline_suggestion,
                    raw_context_summary, model_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(scan_date, market, symbol) DO UPDATE SET
                    name = excluded.name,
                    catalyst_summary = excluded.catalyst_summary,
                    risk_flags_json = excluded.risk_flags_json,
                    risk_level = excluded.risk_level,
                    discipline_suggestion = excluded.discipline_suggestion,
                    raw_context_summary = excluded.raw_context_summary,
                    model_name = excluded.model_name,
                    created_at = excluded.created_at
                """,
                (
                    report.scan_date,
                    report.market,
                    report.symbol,
                    report.name,
                    report.catalyst_summary,
                    flags_json,
                    report.risk_level,
                    report.discipline_suggestion,
                    report.raw_context_summary,
                    report.model_name,
                    now_iso,
                ),
            )

    def list_recent_reports(self, limit: int = 30) -> pd.DataFrame:
        with self.storage.connect() as conn:
            return pd.read_sql_query(
                """
                SELECT scan_date, symbol, name, risk_level, risk_flags_json,
                       catalyst_summary, discipline_suggestion, model_name, created_at
                FROM ai_radar_cache
                ORDER BY scan_date DESC, id DESC
                LIMIT ?
                """,
                conn,
                params=(limit,),
            )

    # ------------------------------------------------------------------
    # Core Analyze Pipeline
    # ------------------------------------------------------------------
    def analyze_stock(
        self,
        symbol: str,
        name: str = "",
        scan_date: str | None = None,
        latest_price: float = 0.0,
        pct_chg: float = 0.0,
        turnover: float = 0.0,
        strategy_reason: str = "",
        force_refresh: bool = False,
        market: str = "CN",
    ) -> RadarAnalysisResult:
        """Analyze candidate stock via SQLite cache -> AKShare context fetch -> OpenAI SDK (or rule fallback)."""
        code = "".join(ch for ch in str(symbol) if ch.isdigit())[-6:]
        target_date = scan_date or dt.date.today().strftime("%Y-%m-%d")

        if not force_refresh:
            cached = self.get_cached_report(symbol=code, scan_date=target_date, market=market)
            if cached is not None:
                return cached

        ctx = self.fetcher.fetch_context(
            symbol=code,
            name=name,
            latest_price=latest_price,
            pct_chg=pct_chg,
            turnover=turnover,
            strategy_reason=strategy_reason,
            as_of_date=target_date,
        )
        prompt_text = ctx.to_prompt_text()
        warnings = list(ctx.fetch_warnings)

        llm_out: RadarLLMOutput | None = None
        used_model = self.model_name

        if self.has_valid_llm_key():
            try:
                llm_out = self._invoke_openai_llm(prompt_text)
            except Exception as exc:
                err_msg = f"LLM 接口调用异常 ({type(exc).__name__}: {exc})"
                logger.warning(err_msg)
                warnings.append(err_msg)
                if not self.allow_rule_fallback:
                    raise RuntimeError(err_msg) from exc
                llm_out = self._deterministic_rule_fallback(ctx)
                used_model = f"rule-fallback(LLM异常降级)"
        else:
            msg = "未检测到 .env 中的有效 LLM_API_KEY，已优雅降级为基于真实公告/财报/新闻的量化规则排雷引擎"
            logger.info(msg)
            warnings.append(msg)
            if not self.allow_rule_fallback:
                raise RuntimeError("未配置 LLM_API_KEY，请在 .env 中配置后重试")
            llm_out = self._deterministic_rule_fallback(ctx)
            used_model = "rule-fallback(未配置LLM_KEY)"

        result = RadarAnalysisResult(
            scan_date=target_date,
            market=market,
            symbol=code,
            name=ctx.name or name or code,
            catalyst_summary=llm_out.catalyst_summary,
            risk_flags=llm_out.risk_flags,
            risk_level=llm_out.risk_level,
            discipline_suggestion=llm_out.discipline_suggestion,
            model_name=used_model,
            cache_hit=False,
            raw_context_summary=prompt_text,
            warnings=warnings,
        )
        self.save_report_to_cache(result)
        return result

    def _invoke_openai_llm(self, user_prompt: str) -> RadarLLMOutput:
        """Call OpenAI-compatible chat completions API enforcing JSON output."""
        client = OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=35.0, max_retries=2)
        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.temperature,
        }

        # Try structured json_object mode first; fallback to standard completion if provider rejects response_format
        try:
            resp = client.chat.completions.create(
                **kwargs,
                response_format={"type": "json_object"},
            )
        except Exception as exc:
            if "response_format" in str(exc).lower() or "400" in str(exc):
                resp = client.chat.completions.create(**kwargs)
            else:
                raise

        content = resp.choices[0].message.content or ""
        return parse_and_validate_radar_json(content)

    @staticmethod
    def _deterministic_rule_fallback(ctx: StockRadarContext) -> RadarLLMOutput:
        """Rule-based structured risk analyzer driven by real CNINFO notices, financials, and news."""
        flags: list[str] = []
        severe_hits = [k for k in ctx.keyword_hits if k in {"立案", "退市风险", "违规担保", "冻结", "预亏"}]
        medium_hits = [k for k in ctx.keyword_hits if k in {"减持", "问询函", "警示函", "下修", "解禁"}]

        for h in severe_hits:
            flags.append(f"公告/舆情命中高危词:{h}")
        for h in medium_hits:
            flags.append(f"近期关注风险:{h}")

        fs = ctx.financial_summary
        deduct_p = fs.get("deduct_profit_yi")
        yoy_p = fs.get("net_profit_yoy_pct")
        debt_r = fs.get("debt_ratio_pct")
        gw_r = fs.get("goodwill_to_equity_pct")

        if deduct_p is not None and deduct_p < 0:
            flags.append(f"最新财报扣非亏损({deduct_p}亿)")
        if yoy_p is not None and yoy_p < -20.0:
            flags.append(f"归母净利同比下滑({yoy_p:+.1f}%)")
        if debt_r is not None and debt_r >= 75.0:
            flags.append(f"高资产负债率({debt_r:.1f}%)")
        if gw_r is not None and gw_r >= 25.0:
            flags.append(f"商誉占净资产较高({gw_r:.1f}%)")
        if ctx.turnover >= 18.0:
            flags.append(f"高换手博弈剧烈({ctx.turnover:.1f}%)")

        if severe_hits or (deduct_p is not None and deduct_p < 0):
            level: RiskLevelType = "HIGH"
        elif flags:
            level = "MEDIUM"
        else:
            level = "LOW"
            flags = ["无明显雷区"]

        # Compose concise catalyst summary from real news/announcements/financials
        cat_parts: list[str] = []
        if ctx.strategy_reason:
            cat_parts.append(f"技术面触发「{ctx.strategy_reason}」")
        if ctx.announcements:
            cat_parts.append(f"近期披露《{ctx.announcements[0]['title'][:28]}》等{len(ctx.announcements)}份公告")
        elif ctx.news_items:
            cat_parts.append(f"近期市场聚焦「{ctx.news_items[0]['title'][:30]}」")
        if fs.get("net_profit_yi") is not None:
            cat_parts.append(
                f"{fs.get('report_period')}归母净利{fs.get('net_profit_yi')}亿元(同比{fs.get('net_profit_yoy_str')})"
            )
        catalyst = "；".join(cat_parts) + "。" if cat_parts else "量价指标异动入选，近7天无重大突发催化公告。"

        suggestion = (
            f"当前排雷评级为 {level}，建议结合20日均线与预设硬止损位严格控制试错仓位，切忌追高或亏损硬扛。（注：客观风控观察要点，不构成投资建议）"
        )
        return RadarLLMOutput(
            catalyst_summary=catalyst,
            risk_flags=flags,
            risk_level=level,
            discipline_suggestion=suggestion,
        )

    @staticmethod
    def format_radar_markdown(
        candidates: list[ScreenedCandidate],
        reports: list[RadarAnalysisResult],
        strategy_name: str,
    ) -> str:
        """Compose Markdown section for mobile push or daily scan preview."""
        rep_map = {r.symbol: r for r in reports}
        lines: list[str] = [
            f"## 📊 【盘后硬初筛 + AI 舆情排雷日报】（策略：`{strategy_name}`）",
            f"> 初筛入选：`{len(candidates)}` 只 | 已完成排雷：`{len(reports)}` 只",
            "",
        ]
        for idx, c in enumerate(candidates, start=1):
            rep = rep_map.get(c.symbol)
            badge = rep.risk_light if rep else "⚪ 未排雷"
            lines.append(
                f"### {idx}. {badge} | {c.name} (`{c.symbol}`) — 现价 `{c.close:.2f}` (`{c.pct_chg:+.2f}%`)"
            )
            lines.append(
                f"- **初筛得分**：`{c.score:.2f}` | **入选信号**：{c.signal_reason} | **成交额**：`{c.amount / 1e8:.2f}` 亿"
            )
            if rep:
                lines.append(f"- **催化摘要**：{rep.catalyst_summary}")
                lines.append(f"- **排雷标签**：`{'` / `'.join(rep.risk_flags)}`")
                lines.append(f"- **纪律观察**：{rep.discipline_suggestion}")
            lines.append("")
        return "\n".join(lines)


def run_daily_screener_and_radar(
    strategy_id: str = "volume_breakout",
    top_n: int = 5,
    custom_symbols: list[str] | None = None,
    push_notify: bool = False,
    dry_run: bool = True,
) -> int:
    """CLI & cron closed-loop runner: Hard Screener -> News/Notice Fetch -> LLM Risk Radar -> Optional Push."""
    storage = LocalStorage()
    adapter = AShareAdapter(storage=storage)
    screener = HardScreener(adapter=adapter, storage=storage)
    analyzer = AIRadarAnalyzer(storage=storage)
    strategy = StrategyRegistry.create(strategy_id)

    print(f"[SCAN] 正在执行第一步【硬指标漏斗初筛】(策略={strategy.name}, TopN={top_n})...")
    candidates = screener.screen(
        strategy=strategy,
        top_n=top_n,
        custom_symbols=custom_symbols,
        require_buy_signal=False if custom_symbols else True,
    )
    if not candidates and not custom_symbols:
        print("[SCAN] 当日活跃池暂无触发严格买入信号(signal=1)标的，切换展示综合趋势强度评分 Top 候选观察池...")
        candidates = screener.screen(
            strategy=strategy,
            top_n=top_n,
            require_buy_signal=False,
        )

    print(f"[SCAN] 初筛完成，共选出 {len(candidates)} 只候选股进入第二步【AI 舆情排雷】...")
    reports: list[RadarAnalysisResult] = []
    for cand in candidates:
        rep = analyzer.analyze_stock(
            symbol=cand.symbol,
            name=cand.name,
            scan_date=cand.date,
            latest_price=cand.close,
            pct_chg=cand.pct_chg,
            turnover=cand.turnover,
            strategy_reason=cand.signal_reason,
        )
        reports.append(rep)
        print(
            f"  -> {rep.risk_light} {rep.name}({rep.symbol}) | cache_hit={rep.cache_hit} | "
            f"model={rep.model_name} | 标签={rep.risk_flags}"
        )

    md_section = analyzer.format_radar_markdown(candidates, reports, strategy_name=strategy.name)
    if push_notify or dry_run:
        notifier = PushNotifier()
        scan_dt = candidates[0].date if candidates else dt.date.today().strftime("%Y-%m-%d")
        notifier.send_markdown(
            title=f"📊 AlphaGuard 盘后初筛与 AI 排雷日报 ({scan_dt})",
            markdown_body=md_section,
            dry_run=dry_run,
        )
    return 0
