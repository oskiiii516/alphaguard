"""Lightweight commuter intraday sentinel (`intraday_watcher.py`).

Key commuter guardrails:
1. Active ONLY during CN trading sessions: 09:30-11:30 and 13:00-15:00 (weekdays), every 3 minutes.
2. Monitors ONLY active HOLDING and WATCHLIST pools (zero full-market heavy scraping).
3. Conclusion-first decision cards (3-second mobile glanceability).
4. Anti-whipsaw lock: MA breakdown alerts are held back until 14:45 tail-session confirmation
   (while Hard Stop-Loss triggers immediately at any minute!).
5. Anti-chasing lock: Watchlist entry alerts are blocked if intraday gain > max_entry_day_pct_chg (6.5%).
6. Anti-averaging-down: Strict zero-forbidden-phrase enforcement.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from apscheduler.schedulers.background import BackgroundScheduler

from core.data.base import BaseMarketAdapter
from core.data.cn_ashare import AShareAdapter
from core.data.storage import LocalStorage
from core.discipline.portfolio import PortfolioManager, PositionRuleCard
from core.discipline.rules import (
    SEVERITY_PRIORITY,
    DisciplineAlert,
    DisciplineEngine,
    assert_no_forbidden_phrases,
)
from core.notifier.push import PushNotifier

logger = logging.getLogger(__name__)


def _parse_hhmm(hhmm: str) -> dt.time:
    parts = hhmm.strip().split(":")
    return dt.time(int(parts[0]), int(parts[1]))


@dataclass
class IntradayDecisionCard:
    """Conclusion-first decision card tailored for mobile App & push notifications."""

    symbol: str
    name: str
    pool_type: str
    check_time: str
    latest_price: float
    day_pct_chg: float
    conclusion_tag: str
    severity: str  # CRITICAL | HIGH | MEDIUM | LOW | SAFE | SUPPRESSED
    action_headline: str
    key_metrics_line: str
    discipline_anchor: str
    should_push: bool = False
    suppression_reason: str = ""


@dataclass
class IntradayCheckResult:
    """Result of a single intraday sentinel sweep."""

    checked_at: str
    in_trading_session: bool
    ma_confirm_unlocked: bool
    skipped_reason: str = ""
    decision_cards: list[IntradayDecisionCard] = field(default_factory=list)
    pushed_count: int = 0
    dedup_suppressed_count: int = 0
    markdown_preview: str = ""


class IntradayWatcher:
    """Commuter intraday sentinel with background APScheduler support."""

    def __init__(
        self,
        storage: LocalStorage | None = None,
        adapter: BaseMarketAdapter | None = None,
        portfolio: PortfolioManager | None = None,
        engine: DisciplineEngine | None = None,
        notifier: PushNotifier | None = None,
        now_fn: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.storage = storage or LocalStorage()
        self.adapter = adapter or AShareAdapter(storage=self.storage)
        self.portfolio = portfolio or PortfolioManager(storage=self.storage)
        self.engine = engine or DisciplineEngine(
            storage=self.storage, adapter=self.adapter, portfolio=self.portfolio
        )
        self.notifier = notifier or PushNotifier()
        self._now_fn = now_fn

        self.guardrails = self.portfolio.get_intraday_guardrails()
        self.poll_interval_sec = int(self.guardrails["poll_interval_seconds"])
        self.sessions: list[tuple[dt.time, dt.time]] = [
            (_parse_hhmm(s[0]), _parse_hhmm(s[1]))
            for s in self.guardrails["trading_sessions"]
        ]
        self.ma_confirm_time = _parse_hhmm(self.guardrails["ma_breakdown_confirm_time"])
        self.max_entry_pct_chg = float(self.guardrails["max_entry_day_pct_chg"])

        self._scheduler: BackgroundScheduler | None = None
        self.last_result: IntradayCheckResult | None = None

    def now_cn(self) -> dt.datetime:
        if self._now_fn is not None:
            return self._now_fn()
        tz_cn = dt.timezone(dt.timedelta(hours=8))
        return dt.datetime.now(tz_cn).replace(tzinfo=None)

    def is_in_trading_session(self, current_dt: dt.datetime | None = None) -> bool:
        """Check if timestamp falls inside weekday 09:30-11:30 or 13:00-15:00."""
        now = current_dt or self.now_cn()
        if now.weekday() >= 5:
            return False
        cur_t = now.time()
        return any(start_t <= cur_t <= end_t for start_t, end_t in self.sessions)

    def is_ma_confirm_window(self, current_dt: dt.datetime | None = None) -> bool:
        """Return True only when current time >= 14:45 (tail-session confirmation)."""
        now = current_dt or self.now_cn()
        return now.time() >= self.ma_confirm_time

    def check_once(
        self,
        force_outside_hours: bool = False,
        push_notify: bool = True,
        dry_run: bool = False,
    ) -> IntradayCheckResult:
        """Execute one lightweight sweep across active HOLDING & WATCHLIST positions."""
        now = self.now_cn()
        now_str = now.strftime("%Y-%m-%d %H:%M:%S")
        today_iso = now.strftime("%Y-%m-%d")
        in_session = self.is_in_trading_session(now)
        ma_unlocked = self.is_ma_confirm_window(now)

        if not in_session and not force_outside_hours:
            res = IntradayCheckResult(
                checked_at=now_str,
                in_trading_session=False,
                ma_confirm_unlocked=ma_unlocked,
                skipped_reason="当前处于非交易时段（仅 09:30-11:30 / 13:00-15:00 自动巡检）",
            )
            self.last_result = res
            return res

        cards = self.portfolio.list_positions(pool_type=None, active_only=True)
        if not cards:
            res = IntradayCheckResult(
                checked_at=now_str,
                in_trading_session=in_session,
                ma_confirm_unlocked=ma_unlocked,
                skipped_reason="当前持仓池与观察池为空",
            )
            self.last_result = res
            return res

        decision_cards: list[IntradayDecisionCard] = []
        alerts_for_dedup: list[DisciplineAlert] = []
        dedup_suppressed = 0

        for pos_card in cards:
            d_card, alert_obj, was_deduped = self._evaluate_intraday_card(
                pos_card, now=now, today_iso=today_iso, ma_unlocked=ma_unlocked
            )
            decision_cards.append(d_card)
            if was_deduped:
                dedup_suppressed += 1
            if alert_obj is not None and d_card.should_push:
                alerts_for_dedup.append(alert_obj)

        # Sort decision cards by urgency: CRITICAL -> HIGH -> MEDIUM -> LOW -> SUPPRESSED -> SAFE
        order_rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "SUPPRESSED": 4, "SAFE": 5}
        decision_cards.sort(key=lambda c: (order_rank.get(c.severity, 9), c.symbol))

        pushable_cards = [c for c in decision_cards if c.should_push]
        md_preview = ""
        pushed_cnt = 0

        if pushable_cards:
            title, md_preview = self.format_conclusion_first_markdown(pushable_cards, now_str)
            if push_notify or dry_run:
                push_res = self.notifier.send_markdown(
                    title=title,
                    markdown_body=md_preview,
                    dry_run=dry_run,
                    print_preview=dry_run,
                )
                if push_res.ok and alerts_for_dedup:
                    self.engine.record_pushed_alerts(alerts_for_dedup)
                    pushed_cnt = len(pushable_cards)

        res = IntradayCheckResult(
            checked_at=now_str,
            in_trading_session=in_session,
            ma_confirm_unlocked=ma_unlocked,
            decision_cards=decision_cards,
            pushed_count=pushed_cnt,
            dedup_suppressed_count=dedup_suppressed,
            markdown_preview=md_preview,
        )
        self.last_result = res
        return res

    def _evaluate_intraday_card(
        self,
        card: PositionRuleCard,
        now: dt.datetime,
        today_iso: str,
        ma_unlocked: bool,
    ) -> tuple[IntradayDecisionCard, DisciplineAlert | None, bool]:
        snap = self.engine.evaluate_position(card, as_of_date=today_iso)
        check_hm = now.strftime("%H:%M")
        disp = f"{card.name}({card.symbol})" if card.name else card.symbol
        anchor = assert_no_forbidden_phrases(self.engine._format_discipline_quote(card))

        price = snap.latest_price
        pct = snap.day_pct_chg
        pnl = snap.pnl_pct
        stop_p = snap.effective_stop_price
        ma_v = snap.ma_defense_value

        candidate_sev = "SAFE"
        rule_code = ""
        conclusion_tag = "✅ 安全垫内"
        headline = f"✅【持有静默】{disp} 运行于纪律安全垫内"
        metrics_line = (
            f"现价 `{price:.2f}` (`{pct:+.2f}%`) | 浮盈亏 `{pnl:+.2f}%` | "
            f"硬止损 `{stop_p or 0:.2f}` (安全垫 `{snap.safety_cushion_pct or 0:+.2f}%`)"
        )
        suppress_reason = ""

        if card.pool_type == "HOLDING":
            # 1. Hard stop-loss NEVER waits for 14:45!
            if stop_p is not None and price <= stop_p + 1e-9:
                candidate_sev = "CRITICAL"
                rule_code = "HARD_STOP_LOSS"
                conclusion_tag = "🔴 结论：立即止损离场"
                headline = f"🔴【结论：立即按纪律止损离场】{disp} 已跌破硬止损红线 `{stop_p:.2f}`！"
                metrics_line = (
                    f"现价 `{price:.2f}` (`{pct:+.2f}%`) | 成本 `{card.cost_price:.2f}` | "
                    f"浮亏 `{pnl:+.2f}%` | 硬止损线 `{stop_p:.2f}`"
                )
            # 2. MA breakdown: guarded by 14:45 tail-session confirmation lock!
            elif ma_v is not None and price < ma_v:
                if ma_unlocked:
                    candidate_sev = "HIGH"
                    rule_code = f"MA{card.ma_defense_period}_BREAKDOWN"
                    conclusion_tag = f"🟠 结论：尾盘确认破MA{card.ma_defense_period}·减仓防守"
                    headline = (
                        f"🟠【结论：{check_hm}尾盘确认失守MA{card.ma_defense_period}·执行防守】{disp}"
                    )
                    metrics_line = (
                        f"现价 `{price:.2f}` < MA{card.ma_defense_period} `{ma_v:.2f}` | "
                        f"浮盈亏 `{pnl:+.2f}%`"
                    )
                else:
                    candidate_sev = "SUPPRESSED"
                    conclusion_tag = f"⏳ 盘中暂破MA{card.ma_defense_period}(待14:45尾盘确认)"
                    suppress_reason = (
                        f"14:45 均线防洗盘锁生效中（当前 {check_hm}），暂不推送以免盘中假破位误导"
                    )
                    headline = f"⏳【待14:45尾盘确认】{disp} 盘中暂低于 MA{card.ma_defense_period} (`{ma_v:.2f}`)"
            else:
                # Check trailing / staged take-profit from engine snapshot
                tp_alerts = [
                    a for a in snap.alerts if a.rule_code.startswith(("TRAILING_", "TIER_TP_"))
                ]
                if tp_alerts:
                    top_a = sorted(tp_alerts, key=lambda x: -x.priority)[0]
                    candidate_sev = top_a.severity
                    rule_code = top_a.rule_code
                    conclusion_tag = "🟢 结论：触发止盈纪律·分批落袋"
                    headline = f"🟢【结论：触发止盈保护·按计划兑现利润】{disp} 浮盈 `{pnl:+.2f}%`"
                    metrics_line = (
                        f"现价 `{price:.2f}` (`{pct:+.2f}%`) | 成本 `{card.cost_price:.2f}` | "
                        f"最高价 `{snap.highest_price:.2f}` (回撤 `{snap.drawdown_from_high_pct:.2f}%`)"
                    )
        else:
            # WATCHLIST: Guarded by 6.5% max intraday entry gain lock!
            if pct > self.max_entry_pct_chg:
                candidate_sev = "SUPPRESSED"
                conclusion_tag = f"⛔ 追高锁拦截(涨幅>{self.max_entry_pct_chg}%)"
                suppress_reason = (
                    f"当日涨幅 `{pct:+.2f}%` 已超过上班族防追高上限锁 `+{self.max_entry_pct_chg:.1f}%`，严禁盘中追高"
                )
                headline = f"⛔【结论：放弃追高】{disp} 当日已涨 `{pct:+.2f}%`，触发 `{self.max_entry_pct_chg}%` 追高上限锁"
                metrics_line = f"现价 `{price:.2f}` (`{pct:+.2f}%`) | 上限锁 `+{self.max_entry_pct_chg:.1f}%`"
            elif (ma_v is None or price >= ma_v) and 1.5 <= pct <= self.max_entry_pct_chg:
                candidate_sev = "LOW"
                rule_code = "WATCHLIST_SWEET_SPOT"
                conclusion_tag = "🔵 结论：观察池温和走强·可关注试错"
                headline = f"🔵【结论：符合低吸/启动区间·可按计划关注】{disp} (`{pct:+.2f}%`)"
                metrics_line = (
                    f"现价 `{price:.2f}` (`{pct:+.2f}%` <= 追高锁 `{self.max_entry_pct_chg}%`) | "
                    f"MA{card.ma_defense_period or 20} `{ma_v or 0:.2f}`"
                )

        should_push = candidate_sev in {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
        was_deduped = False
        alert_obj: DisciplineAlert | None = None

        if should_push:
            if self.engine.is_severity_pushed_on_date(today_iso, card.market, card.symbol, candidate_sev):
                should_push = False
                was_deduped = True
                suppress_reason = f"今日同股同级别 ({candidate_sev}) 已推送过，自动去重免打扰"
            else:
                msg_body = assert_no_forbidden_phrases(f"- {metrics_line}\n- {anchor}")
                alert_obj = DisciplineAlert(
                    alert_date=today_iso,
                    market=card.market,
                    symbol=card.symbol,
                    name=card.name,
                    rule_code=rule_code,
                    severity=candidate_sev,
                    priority=SEVERITY_PRIORITY.get(candidate_sev, 40),
                    title=headline,
                    message=msg_body,
                )

        d_card = IntradayDecisionCard(
            symbol=card.symbol,
            name=card.name,
            pool_type=card.pool_type,
            check_time=check_hm,
            latest_price=price,
            day_pct_chg=pct,
            conclusion_tag=conclusion_tag,
            severity=candidate_sev,
            action_headline=assert_no_forbidden_phrases(headline),
            key_metrics_line=assert_no_forbidden_phrases(metrics_line),
            discipline_anchor=anchor,
            should_push=should_push,
            suppression_reason=suppress_reason,
        )
        return d_card, alert_obj, was_deduped

    @staticmethod
    def format_conclusion_first_markdown(
        cards: list[IntradayDecisionCard], checked_at: str
    ) -> tuple[str, str]:
        """Format ultra-concise conclusion-first cards for instant mobile decision-making."""
        top = cards[0]
        title = f"{top.conclusion_tag} | {top.name or top.symbol} 等{len(cards)}条盘中哨兵提醒"
        lines = [
            f"# ⚡ AlphaGuard 盘中哨兵决策卡 ({checked_at[11:16]})",
            "",
        ]
        for idx, c in enumerate(cards, start=1):
            lines.append(f"### {idx}. {c.action_headline}")
            lines.append(f"- **核心数据**：{c.key_metrics_line}")
            lines.append(f"- {c.discipline_anchor}")
            lines.append("")
        lines.append("*结论先行 · 严守预设纪律 · 盘中不临时起意*")
        body = assert_no_forbidden_phrases("\n".join(lines))
        return title, body

    # ------------------------------------------------------------------
    # Background Scheduler Lifecycle (3-minute polling)
    # ------------------------------------------------------------------
    def start_background(self) -> bool:
        if self._scheduler is not None and self._scheduler.running:
            return True
        self._scheduler = BackgroundScheduler()
        self._scheduler.add_job(
            self.check_once,
            "interval",
            seconds=self.poll_interval_sec,
            id="alphaguard_intraday_sentinel",
            replace_existing=True,
            kwargs={"force_outside_hours": False, "push_notify": True, "dry_run": False},
        )
        self._scheduler.start()
        logger.info("AlphaGuard 盘中哨兵已启动 (轮询间隔=%ds)", self.poll_interval_sec)
        return True

    def stop_background(self) -> bool:
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        self._scheduler = None
        return False

    @property
    def is_running(self) -> bool:
        return bool(self._scheduler is not None and self._scheduler.running)

    def status_dict(self) -> dict[str, Any]:
        now = self.now_cn()
        return {
            "running": self.is_running,
            "poll_interval_seconds": self.poll_interval_sec,
            "in_trading_session": self.is_in_trading_session(now),
            "ma_confirm_unlocked": self.is_ma_confirm_window(now),
            "guardrails": self.guardrails,
            "last_checked_at": self.last_result.checked_at if self.last_result else None,
        }
