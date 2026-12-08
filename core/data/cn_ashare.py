"""A-Share market data adapter (AKShare primary + Baostock fallback + SQLite incremental cache)."""

from __future__ import annotations

import datetime as dt
import logging
import random
import re
import time
from typing import Any, Callable

import akshare as ak
import baostock as bs
import pandas as pd

from core.config_loader import load_config
from core.data.base import (
    STANDARD_OHLCV_COLUMNS,
    AdjustType,
    BaseMarketAdapter,
    DataFetchError,
)
from core.data.storage import LocalStorage

logger = logging.getLogger(__name__)


def _parse_date(date_str: str) -> dt.date:
    cleaned = re.sub(r"[^0-9]", "", str(date_str).strip())
    if len(cleaned) != 8:
        raise ValueError(f"Invalid date format: {date_str!r} (expected YYYY-MM-DD or YYYYMMDD)")
    return dt.date(int(cleaned[:4]), int(cleaned[4:6]), int(cleaned[6:8]))


class AShareAdapter(BaseMarketAdapter):
    """China A-Share data adapter (`market="CN"`).

    Features:
    - Request throttling (random jitter) + exponential backoff retry.
    - EastMoney push2 circuit breaker to prevent prolonged IP bans on Push2RateLimitError.
    - Multi-tier source chain: AKShare (Tencent / EastMoney) -> Baostock fallback.
    - SQLite incremental sync with 1-bar overlap check to detect ex-dividend qfq shifts.
    """

    market: str = "CN"
    _em_circuit_open_until: float = 0.0  # Timestamp until which EastMoney push2 is skipped

    def __init__(
        self,
        storage: LocalStorage | None = None,
        config: dict[str, Any] | None = None,
        enable_throttle: bool = True,
        now_fn: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.storage = storage or LocalStorage()
        cfg = config if config is not None else load_config()
        throttle_cfg = cfg.get("market", {}).get("throttle", {})
        self.enable_throttle = enable_throttle
        self.min_delay = float(throttle_cfg.get("min_delay_sec", 0.35))
        self.max_delay = float(throttle_cfg.get("max_delay_sec", 0.95))
        self.max_retries = int(throttle_cfg.get("max_retries", 3))
        self.backoff_base = float(throttle_cfg.get("backoff_base_sec", 1.2))
        self._now_fn = now_fn
        self.last_fetch_meta: dict[str, Any] = {}

    def _now_cn(self) -> dt.datetime:
        """Return current China Standard Time (UTC+8) or injected test clock."""
        if self._now_fn is not None:
            return self._now_fn()
        tz_cn = dt.timezone(dt.timedelta(hours=8))
        return dt.datetime.now(tz_cn).replace(tzinfo=None)

    def _is_intraday_unsettled(self) -> tuple[bool, dt.date]:
        """Check if current CN time is on a weekday before 15:05 market settlement."""
        now = self._now_cn()
        today = now.date()
        is_trading_weekday = today.weekday() < 5
        unsettled = is_trading_weekday and (now.time() < dt.time(15, 5))
        return unsettled, today

    def _persist_bars_safely(
        self,
        df: pd.DataFrame,
        symbol: str,
        req_start_dt: dt.date,
        req_end_dt: dt.date,
        asset_type: str,
        adjust: str,
    ) -> int:
        """Persist settled historical bars to SQLite while keeping pre-15:05 today's bar ephemeral."""
        unsettled, today = self._is_intraday_unsettled()
        today_iso = today.strftime("%Y-%m-%d")

        if unsettled and req_end_dt >= today:
            df_to_save = df[df["date"] < today_iso].copy() if not df.empty else df
            settled_end_dt = today - dt.timedelta(days=1)
        else:
            df_to_save = df
            settled_end_dt = req_end_dt

        written = 0
        if df_to_save is not None and not df_to_save.empty:
            written = self.storage.upsert_daily_bars(
                df_to_save,
                market=self.market,
                symbol=symbol,
                asset_type=asset_type,
                adjust=adjust,
            )

        if settled_end_dt >= req_start_dt:
            self.storage.update_covered_range(
                self.market,
                symbol,
                req_start_dt.strftime("%Y-%m-%d"),
                settled_end_dt.strftime("%Y-%m-%d"),
                asset_type=asset_type,
                adjust=adjust,
            )
        return written

    # ------------------------------------------------------------------
    # Symbol Normalization Helpers
    # ------------------------------------------------------------------
    def normalize_symbol(self, symbol: str) -> str:
        """Extract 6-digit A-share ticker code (e.g. 'sh600519' / '600519.SH' -> '600519')."""
        raw = str(symbol).strip().upper()
        match = re.search(r"(\d{6})", raw)
        if not match:
            raise ValueError(f"无法识别的 A 股代码格式: {symbol!r}（请输入6位数字代码，如 600519 或 000001）")
        return match.group(1)

    def to_prefixed_symbol(self, symbol: str, is_index: bool = False) -> str:
        """Convert 6-digit code to 'sh600519' / 'sz000001' / 'bj430047'."""
        raw = str(symbol).strip().lower()
        if re.match(r"^(sh|sz|bj)\d{6}$", raw):
            return raw
        code = self.normalize_symbol(symbol)
        if is_index:
            if code.startswith("399"):
                return f"sz{code}"
            return f"sh{code}"
        if code.startswith(("6", "9", "5")):
            return f"sh{code}"
        if code.startswith(("0", "3", "1", "2")):
            return f"sz{code}"
        if code.startswith(("4", "8")):
            return f"bj{code}"
        return f"sh{code}"

    def to_baostock_symbol(self, symbol: str, is_index: bool = False) -> str:
        """Convert 6-digit code to Baostock format 'sh.600519' / 'sz.000001'."""
        prefixed = self.to_prefixed_symbol(symbol, is_index=is_index)
        return f"{prefixed[:2]}.{prefixed[2:]}"

    # ------------------------------------------------------------------
    # Throttling & Retry Engine
    # ------------------------------------------------------------------
    def _throttle_sleep(self) -> None:
        if self.enable_throttle and self.max_delay > 0:
            delay = random.uniform(self.min_delay, self.max_delay)
            time.sleep(delay)

    def _is_em_rate_limited(self, exc: BaseException) -> bool:
        err_name = type(exc).__name__
        msg = str(exc)
        return (
            "Push2RateLimitError" in err_name
            or "限流" in msg
            or "RemoteDisconnected" in msg
            or "Connection aborted" in msg
        )

    def _call_with_retry(
        self,
        fn: Callable[[], pd.DataFrame],
        source_name: str,
        is_eastmoney: bool = False,
    ) -> pd.DataFrame:
        if is_eastmoney and time.time() < AShareAdapter._em_circuit_open_until:
            remaining = int(AShareAdapter._em_circuit_open_until - time.time())
            raise DataFetchError(f"东财接口处于防封禁冷却期（剩余 {remaining}s），自动跳过")

        last_exc: BaseException | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                self._throttle_sleep()
                return fn()
            except Exception as exc:
                last_exc = exc
                if is_eastmoney and self._is_em_rate_limited(exc):
                    # Immediately open circuit for 10 minutes as advised by AKShare
                    AShareAdapter._em_circuit_open_until = time.time() + 600.0
                    logger.warning(
                        "[%s] 检测到东财 push2 限流，开启 10 分钟熔断保护并切换备用源: %s",
                        source_name,
                        exc,
                    )
                    break
                if attempt < self.max_retries:
                    wait_sec = (self.backoff_base ** attempt) + random.uniform(0.1, 0.4)
                    logger.warning(
                        "[%s] 第 %d/%d 次请求异常 (%s)，%.2fs 后重试...",
                        source_name,
                        attempt,
                        self.max_retries,
                        exc,
                        wait_sec,
                    )
                    time.sleep(wait_sec)
        raise DataFetchError(f"数据源 [{source_name}] 请求失败: {last_exc}") from last_exc

    # ------------------------------------------------------------------
    # Public Daily Bars API (with SQLite Incremental Sync)
    # ------------------------------------------------------------------
    def get_daily_bars(
        self,
        symbol: str,
        start_date: str,
        end_date: str,
        adjust: AdjustType = "qfq",
        use_cache: bool = True,
    ) -> pd.DataFrame:
        code = self.normalize_symbol(symbol)
        req_start = _parse_date(start_date)
        req_end = _parse_date(end_date)
        if req_start > req_end:
            raise ValueError(f"start_date ({start_date}) 不能晚于 end_date ({end_date})")

        req_start_iso = req_start.strftime("%Y-%m-%d")
        req_end_iso = req_end.strftime("%Y-%m-%d")

        if not use_cache:
            df_remote, src = self._fetch_stock_bars_remote(code, req_start, req_end, adjust)
            self.last_fetch_meta = {
                "symbol": code,
                "cache_hit": False,
                "incremental_fetched": len(df_remote),
                "source": src,
            }
            return df_remote

        min_cached, max_cached, cnt = self.storage.get_cached_date_bounds(
            market=self.market,
            symbol=code,
            asset_type="STOCK",
            adjust=adjust,
        )
        cov_start, cov_end = self.storage.get_covered_range(
            market=self.market,
            symbol=code,
            asset_type="STOCK",
            adjust=adjust,
        )

        unsettled, today_cn = self._is_intraday_unsettled()
        today_iso = today_cn.strftime("%Y-%m-%d")

        # Case 1: Empty cache -> full fetch and store (filtering out unsettled intraday bar from DB)
        if cnt == 0 or min_cached is None or max_cached is None:
            df_remote, src = self._fetch_stock_bars_remote(code, req_start, req_end, adjust)
            written = self._persist_bars_safely(
                df_remote, code, req_start, req_end, asset_type="STOCK", adjust=adjust
            )
            self.last_fetch_meta = {
                "symbol": code,
                "cache_hit": False,
                "incremental_fetched": len(df_remote),
                "persisted_rows": written,
                "intraday_ephemeral": bool(unsettled and req_end >= today_cn),
                "source": src,
            }
            return df_remote[
                (df_remote["date"] >= req_start_iso) & (df_remote["date"] <= req_end_iso)
            ].reset_index(drop=True)

        min_cached_dt = _parse_date(cov_start) if cov_start else _parse_date(min_cached)
        max_cached_dt = _parse_date(cov_end) if cov_end else _parse_date(max_cached)
        first_bar_dt = _parse_date(min_cached)
        last_bar_dt = _parse_date(max_cached)
        fetched_rows = 0
        used_sources: list[str] = []
        ephemeral_today_df: pd.DataFrame | None = None
        did_full_refresh = False

        # Case 2: Need earlier history before covered_start (overlap first_bar_dt to detect ex-dividend shift)
        if req_start < min_cached_dt:
            head_end = max(min_cached_dt - dt.timedelta(days=1), first_bar_dt)
            df_head, src_head = self._fetch_stock_bars_remote(code, req_start, head_end, adjust)
            used_sources.append(src_head)

            need_full_refresh = False
            if adjust in ("qfq", "hfq") and not df_head.empty:
                overlap_head = df_head[df_head["date"] == min_cached]
                if not overlap_head.empty:
                    cached_first = self.storage.load_daily_bars(
                        self.market, code, min_cached, min_cached, asset_type="STOCK", adjust=adjust
                    )
                    if not cached_first.empty:
                        old_c = float(cached_first.iloc[0]["close"])
                        new_c = float(overlap_head.iloc[-1]["close"])
                        if abs(old_c - new_c) > 1e-3:
                            logger.info(
                                "[%s] 前向扩展检测到除权变动 (日期=%s, 缓存=%s, 最新=%s)，触发全量重刷",
                                code,
                                min_cached,
                                old_c,
                                new_c,
                            )
                            need_full_refresh = True

            if need_full_refresh:
                full_start = min(req_start, min_cached_dt)
                full_end = max(req_end, max_cached_dt)
                self.storage.clear_symbol_bars(self.market, code, asset_type="STOCK", adjust=adjust)
                df_full, src_full = self._fetch_stock_bars_remote(code, full_start, full_end, adjust)
                used_sources.append(f"{src_full}(full_re_adj)")
                self._persist_bars_safely(
                    df_full, code, full_start, full_end, asset_type="STOCK", adjust=adjust
                )
                if unsettled and not df_full.empty:
                    ephemeral_today_df = df_full[df_full["date"] >= today_iso].copy()
                fetched_rows = len(df_full)
                did_full_refresh = True
            else:
                new_head_only = df_head[df_head["date"] < min_cached] if not df_head.empty else df_head
                self._persist_bars_safely(
                    df_head,
                    code,
                    req_start,
                    max_cached_dt,
                    asset_type="STOCK",
                    adjust=adjust,
                )
                fetched_rows += len(new_head_only)

        # Case 3: Need newer bars after covered_end (overlap last_bar_dt for ex-dividend check & intraday protection)
        if not did_full_refresh and req_end > max_cached_dt:
            df_tail, src_tail = self._fetch_stock_bars_remote(code, last_bar_dt, req_end, adjust)
            used_sources.append(src_tail)
            if not df_tail.empty:
                overlap_rows = df_tail[df_tail["date"] == max_cached]
                need_full_refresh = False
                if adjust in ("qfq", "hfq") and not overlap_rows.empty:
                    cached_overlap = self.storage.load_daily_bars(
                        self.market, code, max_cached, max_cached, asset_type="STOCK", adjust=adjust
                    )
                    if not cached_overlap.empty:
                        old_close = float(cached_overlap.iloc[-1]["close"])
                        new_close = float(overlap_rows.iloc[-1]["close"])
                        if abs(old_close - new_close) > 1e-3:
                            logger.info(
                                "[%s] 检测到除权复权因子变动 (重叠日=%s, 旧close=%s, 新close=%s)，自动全量重拉覆盖缓存",
                                code,
                                max_cached,
                                old_close,
                                new_close,
                            )
                            need_full_refresh = True

                if need_full_refresh:
                    full_start = min(req_start, min_cached_dt)
                    self.storage.clear_symbol_bars(
                        self.market, code, asset_type="STOCK", adjust=adjust
                    )
                    df_full, src_full = self._fetch_stock_bars_remote(
                        code, full_start, req_end, adjust
                    )
                    used_sources.append(f"{src_full}(full_re_adj)")
                    self._persist_bars_safely(
                        df_full, code, full_start, req_end, asset_type="STOCK", adjust=adjust
                    )
                    if unsettled and not df_full.empty:
                        ephemeral_today_df = df_full[df_full["date"] >= today_iso].copy()
                    fetched_rows = len(df_full)
                else:
                    new_only = df_tail[df_tail["date"] > max_cached]
                    self._persist_bars_safely(
                        df_tail,
                        code,
                        min(req_start, min_cached_dt),
                        req_end,
                        asset_type="STOCK",
                        adjust=adjust,
                    )
                    if unsettled:
                        ephemeral_today_df = df_tail[df_tail["date"] >= today_iso].copy()
                    fetched_rows += len(new_only)
            else:
                self._persist_bars_safely(
                    df_tail,
                    code,
                    min(req_start, min_cached_dt),
                    req_end,
                    asset_type="STOCK",
                    adjust=adjust,
                )

        self.last_fetch_meta = {
            "symbol": code,
            "cache_hit": len(used_sources) == 0,
            "incremental_fetched": fetched_rows,
            "intraday_ephemeral": bool(
                ephemeral_today_df is not None and not ephemeral_today_df.empty
            ),
            "source": "SQLite_Cache" if not used_sources else "+".join(used_sources),
        }
        result_df = self.storage.load_daily_bars(
            self.market, code, req_start_iso, req_end_iso, asset_type="STOCK", adjust=adjust
        )
        if ephemeral_today_df is not None and not ephemeral_today_df.empty:
            ephemeral_in_range = ephemeral_today_df[
                (ephemeral_today_df["date"] >= req_start_iso)
                & (ephemeral_today_df["date"] <= req_end_iso)
            ]
            if not ephemeral_in_range.empty:
                result_df = self.validate_and_format_ohlcv(
                    pd.concat([result_df, ephemeral_in_range], ignore_index=True)
                )
        return result_df

    def get_index_daily_bars(
        self,
        symbol: str = "000300",
        start_date: str = "2024-01-01",
        end_date: str | None = None,
        use_cache: bool = True,
    ) -> pd.DataFrame:
        code = self.normalize_symbol(symbol)
        req_start = _parse_date(start_date)
        req_end = _parse_date(end_date) if end_date else dt.date.today()
        req_start_iso = req_start.strftime("%Y-%m-%d")
        req_end_iso = req_end.strftime("%Y-%m-%d")

        cov_s, cov_e = self.storage.get_covered_range(
            self.market, code, asset_type="INDEX", adjust="none"
        )
        if use_cache:
            min_c, max_c, cnt = self.storage.get_cached_date_bounds(
                self.market, code, asset_type="INDEX", adjust="none"
            )
            if cnt > 0 and (cov_s or min_c) and (cov_e or max_c):
                min_dt = _parse_date(cov_s or min_c)
                max_dt = _parse_date(cov_e or max_c)
                if req_start >= min_dt and req_end <= max_dt:
                    self.last_fetch_meta = {
                        "symbol": code,
                        "cache_hit": True,
                        "incremental_fetched": 0,
                        "source": "SQLite_Cache",
                    }
                    return self.storage.load_daily_bars(
                        self.market, code, req_start_iso, req_end_iso, asset_type="INDEX", adjust="none"
                    )

        df_idx, src = self._fetch_index_bars_remote(code, req_start, req_end)
        self.last_fetch_meta = {
            "symbol": code,
            "cache_hit": False,
            "incremental_fetched": len(df_idx),
            "source": src,
        }
        if use_cache and not df_idx.empty:
            self._persist_bars_safely(
                df_idx, code, req_start, req_end, asset_type="INDEX", adjust="none"
            )
            return df_idx[
                (df_idx["date"] >= req_start_iso) & (df_idx["date"] <= req_end_iso)
            ].reset_index(drop=True)
        return df_idx

    # ------------------------------------------------------------------
    # Stock Universe Snapshot (Spot Quotes)
    # ------------------------------------------------------------------
    def get_stock_list(self, force_refresh: bool = False) -> pd.DataFrame:
        """Fetch full A-share stock list with latest price, pct_chg, amount, turnover."""
        if not force_refresh:
            cached_df, updated_at = self.storage.load_stock_universe(self.market)
            if not cached_df.empty and updated_at:
                # Reuse same-day universe snapshot unless force_refresh=True
                today_prefix = dt.date.today().strftime("%Y-%m-%d")
                if updated_at.startswith(today_prefix):
                    return cached_df

        errors: list[str] = []

        # Source 1: AKShare Tencent Spot (fast, stable, no EastMoney push2 rate limit)
        if hasattr(ak, "stock_zh_a_spot_tx"):
            try:
                raw_tx = self._call_with_retry(
                    lambda: ak.stock_zh_a_spot_tx(),
                    source_name="ak.stock_zh_a_spot_tx",
                    is_eastmoney=False,
                )
                if raw_tx is not None and not raw_tx.empty:
                    df_uni = pd.DataFrame(
                        {
                            "symbol": raw_tx["code"].astype(str).str.extract(r"(\d{6})")[0],
                            "name": raw_tx["name"].astype(str).str.strip(),
                            "latest_price": pd.to_numeric(raw_tx["zxj"], errors="coerce").fillna(0.0),
                            "pct_chg": pd.to_numeric(raw_tx["zdf"], errors="coerce").fillna(0.0),
                            # Tencent spot 'turnover' column is transaction amount in 10,000 RMB (万元)
                            "amount": pd.to_numeric(raw_tx["turnover"], errors="coerce").fillna(0.0)
                            * 10000.0,
                            "turnover": pd.to_numeric(raw_tx["hsl"], errors="coerce").fillna(0.0),
                        }
                    ).dropna(subset=["symbol"])
                    self.storage.save_stock_universe(self.market, df_uni)
                    return df_uni
            except Exception as exc:
                errors.append(f"spot_tx: {exc}")

        # Source 2: AKShare EastMoney Spot (with circuit breaker)
        if hasattr(ak, "stock_zh_a_spot_em"):
            try:
                raw_em = self._call_with_retry(
                    lambda: ak.stock_zh_a_spot_em(),
                    source_name="ak.stock_zh_a_spot_em",
                    is_eastmoney=True,
                )
                if raw_em is not None and not raw_em.empty:
                    df_uni = pd.DataFrame(
                        {
                            "symbol": raw_em["代码"].astype(str).str.zfill(6),
                            "name": raw_em["名称"].astype(str).str.strip(),
                            "latest_price": pd.to_numeric(raw_em["最新价"], errors="coerce").fillna(0.0),
                            "pct_chg": pd.to_numeric(raw_em["涨跌幅"], errors="coerce").fillna(0.0),
                            "amount": pd.to_numeric(raw_em["成交额"], errors="coerce").fillna(0.0),
                            "turnover": pd.to_numeric(raw_em["换手率"], errors="coerce").fillna(0.0),
                        }
                    )
                    self.storage.save_stock_universe(self.market, df_uni)
                    return df_uni
            except Exception as exc:
                errors.append(f"spot_em: {exc}")

        # Source 3: Fallback to cached universe if available, else code-name list
        cached_df, _ = self.storage.load_stock_universe(self.market)
        if not cached_df.empty:
            logger.warning("实时行情源暂时不可用 (%s)，降级返回本地缓存股票池", "; ".join(errors))
            return cached_df

        try:
            raw_codes = self._call_with_retry(
                lambda: ak.stock_info_a_code_name(),
                source_name="ak.stock_info_a_code_name",
            )
            df_uni = pd.DataFrame(
                {
                    "symbol": raw_codes["code"].astype(str).str.zfill(6),
                    "name": raw_codes["name"].astype(str).str.strip(),
                    "latest_price": 0.0,
                    "pct_chg": 0.0,
                    "amount": 0.0,
                    "turnover": 0.0,
                }
            )
            self.storage.save_stock_universe(self.market, df_uni)
            return df_uni
        except Exception as exc:
            errors.append(f"code_name: {exc}")
            raise DataFetchError(f"无法获取 A 股代码列表，所有数据源均失败: {'; '.join(errors)}") from exc

    # ------------------------------------------------------------------
    # Internal Remote Fetchers (AKShare Primary -> Baostock Fallback)
    # ------------------------------------------------------------------
    def _fetch_stock_bars_remote(
        self,
        code: str,
        start_dt: dt.date,
        end_dt: dt.date,
        adjust: AdjustType,
    ) -> tuple[pd.DataFrame, str]:
        errors: list[str] = []
        ak_adj = "" if adjust == "none" else adjust

        # Look back 10 calendar days so the first requested trading day gets an exact pct_chg
        fetch_start_dt = start_dt - dt.timedelta(days=12)
        start_ymd = fetch_start_dt.strftime("%Y%m%d")
        end_ymd = end_dt.strftime("%Y%m%d")
        req_start_iso = start_dt.strftime("%Y-%m-%d")
        req_end_iso = end_dt.strftime("%Y-%m-%d")

        # 1. Primary A: AKShare Tencent Daily (ak.stock_zh_a_hist_tx) - stable & no push2 ban
        if hasattr(ak, "stock_zh_a_hist_tx"):
            prefixed = self.to_prefixed_symbol(code, is_index=False)
            try:
                raw_tx = self._call_with_retry(
                    lambda: ak.stock_zh_a_hist_tx(
                        symbol=prefixed,
                        start_date=start_ymd,
                        end_date=end_ymd,
                        adjust=ak_adj,
                    ),
                    source_name="AKShare(tx)",
                    is_eastmoney=False,
                )
                if raw_tx is not None and not raw_tx.empty:
                    df = raw_tx.copy()
                    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
                    df = df.sort_values("date").reset_index(drop=True)
                    close_num = pd.to_numeric(df["close"], errors="coerce")
                    df["pct_chg"] = (close_num.pct_change() * 100.0).round(4).fillna(0.0)
                    # TX turnover is decimal ratio (e.g. 0.0020 -> 0.20%)
                    df["turnover"] = (
                        pd.to_numeric(df.get("turnover", 0.0), errors="coerce").fillna(0.0) * 100.0
                    ).round(4)
                    std_df = self.validate_and_format_ohlcv(df)
                    std_df = std_df[
                        (std_df["date"] >= req_start_iso) & (std_df["date"] <= req_end_iso)
                    ].reset_index(drop=True)
                    return std_df, "AKShare(tx)"
            except Exception as exc:
                errors.append(f"AKShare(tx): {exc}")

        # 2. Primary B: AKShare EastMoney Daily (ak.stock_zh_a_hist_em / legacy stock_zh_a_hist)
        em_fn = getattr(ak, "stock_zh_a_hist_em", None) or getattr(ak, "stock_zh_a_hist", None)
        if em_fn is not None:
            try:
                raw_em = self._call_with_retry(
                    lambda: em_fn(
                        symbol=code,
                        period="daily",
                        start_date=start_dt.strftime("%Y%m%d"),
                        end_date=end_ymd,
                        adjust=ak_adj,
                    ),
                    source_name="AKShare(em)",
                    is_eastmoney=True,
                )
                if raw_em is not None and not raw_em.empty:
                    df = pd.DataFrame(
                        {
                            "date": raw_em["日期"],
                            "open": raw_em["开盘"],
                            "high": raw_em["最高"],
                            "low": raw_em["最低"],
                            "close": raw_em["收盘"],
                            # EastMoney volume is in lots (手), convert to shares (股)
                            "volume": pd.to_numeric(raw_em["成交量"], errors="coerce").fillna(0.0)
                            * 100.0,
                            "amount": raw_em["成交额"],
                            "pct_chg": raw_em["涨跌幅"],
                            "turnover": raw_em["换手率"],
                        }
                    )
                    std_df = self.validate_and_format_ohlcv(df)
                    return std_df, "AKShare(em)"
            except Exception as exc:
                errors.append(f"AKShare(em): {exc}")

        # 3. Fallback: Baostock historical K-data
        try:
            std_bs = self._fetch_from_baostock(
                code=code, start_dt=start_dt, end_dt=end_dt, adjust=adjust, is_index=False
            )
            return std_bs, "Baostock(fallback)"
        except Exception as exc:
            errors.append(f"Baostock: {exc}")

        raise DataFetchError(
            f"拉取股票 [{code}] ({req_start_iso} ~ {req_end_iso}) 行情失败，所有主备数据源均不可用: "
            + " | ".join(errors)
        )

    def _fetch_index_bars_remote(
        self,
        code: str,
        start_dt: dt.date,
        end_dt: dt.date,
    ) -> tuple[pd.DataFrame, str]:
        errors: list[str] = []
        fetch_start_dt = start_dt - dt.timedelta(days=12)
        req_start_iso = start_dt.strftime("%Y-%m-%d")
        req_end_iso = end_dt.strftime("%Y-%m-%d")
        prefixed = self.to_prefixed_symbol(code, is_index=True)

        # 1. AKShare Tencent Index Daily
        if hasattr(ak, "index_zh_daily_tx"):
            try:
                raw_tx = self._call_with_retry(
                    lambda: ak.index_zh_daily_tx(
                        symbol=prefixed,
                        start_date=fetch_start_dt.strftime("%Y%m%d"),
                        end_date=end_dt.strftime("%Y%m%d"),
                    ),
                    source_name="AKShare(index_tx)",
                    is_eastmoney=False,
                )
                if raw_tx is not None and not raw_tx.empty:
                    df = raw_tx.copy()
                    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
                    df = df.sort_values("date").reset_index(drop=True)
                    close_num = pd.to_numeric(df["close"], errors="coerce")
                    df["pct_chg"] = (close_num.pct_change() * 100.0).round(4).fillna(0.0)
                    df["turnover"] = (
                        pd.to_numeric(df.get("turnover", 0.0), errors="coerce").fillna(0.0) * 100.0
                    ).round(4)
                    std_df = self.validate_and_format_ohlcv(df)
                    std_df = std_df[
                        (std_df["date"] >= req_start_iso) & (std_df["date"] <= req_end_iso)
                    ].reset_index(drop=True)
                    return std_df, "AKShare(index_tx)"
            except Exception as exc:
                errors.append(f"index_tx: {exc}")

        # 2. Baostock Index Fallback
        try:
            std_bs = self._fetch_from_baostock(
                code=code, start_dt=start_dt, end_dt=end_dt, adjust="none", is_index=True
            )
            return std_bs, "Baostock(index_fallback)"
        except Exception as exc:
            errors.append(f"Baostock(index): {exc}")

        raise DataFetchError(f"拉取指数 [{code}] 行情失败: {' | '.join(errors)}")

    def _fetch_from_baostock(
        self,
        code: str,
        start_dt: dt.date,
        end_dt: dt.date,
        adjust: AdjustType,
        is_index: bool = False,
    ) -> pd.DataFrame:
        bs_code = self.to_baostock_symbol(code, is_index=is_index)
        adj_map = {"qfq": "2", "hfq": "1", "none": "3"}
        adj_flag = "3" if is_index else adj_map.get(adjust, "2")
        fields = (
            "date,open,high,low,close,volume,amount,pctChg"
            if is_index
            else "date,open,high,low,close,volume,amount,turn,pctChg"
        )

        self._throttle_sleep()
        lg = bs.login()
        if lg.error_code != "0":
            raise DataFetchError(f"Baostock 登录失败: {lg.error_msg}")
        try:
            rs = bs.query_history_k_data_plus(
                bs_code,
                fields,
                start_date=start_dt.strftime("%Y-%m-%d"),
                end_date=end_dt.strftime("%Y-%m-%d"),
                frequency="d",
                adjustflag=adj_flag,
            )
            if rs.error_code != "0":
                raise DataFetchError(f"Baostock 查询错误 ({rs.error_code}): {rs.error_msg}")
            rows: list[list[str]] = []
            while rs.next():
                rows.append(rs.get_row_data())
        finally:
            bs.logout()

        if not rows:
            return pd.DataFrame(columns=STANDARD_OHLCV_COLUMNS)

        raw_df = pd.DataFrame(rows, columns=rs.fields)
        raw_df = raw_df.rename(columns={"pctChg": "pct_chg", "turn": "turnover"})
        if "turnover" not in raw_df.columns:
            raw_df["turnover"] = 0.0
        return self.validate_and_format_ohlcv(raw_df)
