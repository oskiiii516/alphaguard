"""Trading discipline rule engine: stop-loss, MA defense, staged/trailing take-profit, and deduplication."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from core.data.base import BaseMarketAdapter
from core.data.cn_ashare import AShareAdapter
from core.data.storage import LocalStorage
from core.discipline.portfolio import PortfolioManager, PositionRuleCard

# Hard guard: none of these phrases may EVER appear in generated risk-control messages
FORBIDDEN_AVERAGING_DOWN_TERMS: tuple[str, ...] = (
    "补仓",
    "摊低成本",
    "摊薄成本",
    "越跌越买",
    "逢低加仓",
    "抄底加仓",
)

SEVERITY_PRIORITY: dict[str, int] = {
    "CRITICAL": 100,  # 硬止损击穿（最高置顶）
    "HIGH": 80,       # 均线破位防守 / 移动止盈回撤触发
    "MEDIUM": 60,     # 分批止盈阶梯达标
    "LOW": 40,        # 观察池提醒
}


@dataclass
class DisciplineAlert:
    """Single triggered risk-control or profit-taking alert."""

    alert_date: str
    market: str
    symbol: str
    name: str
    rule_code: str
    severity: str  # CRITICAL | HIGH | MEDIUM | LOW
    priority: int
    title: str
    message: str
    dedup_skipped: bool = False


@dataclass
class PositionEvalSnapshot:
    """Real-time discipline evaluation snapshot for UI dashboard & CLI table."""

    card: PositionRuleCard
    eval_date: str
    latest_price: float
    day_pct_chg: float
    pnl_pct: float
    pnl_amount: float
    effective_stop_price: float | None
    safety_cushion_pct: float | None  # Distance above hard stop-loss (%)
    ma_defense_value: float | None
    highest_price: float
    drawdown_from_high_pct: float
    alerts: list[DisciplineAlert] = field(default_factory=list)


@dataclass
class PatrolReport:
    """Aggregated output of a portfolio risk-control patrol run."""

    patrol_date: str
    snapshots: list[PositionEvalSnapshot]
    all_triggered_alerts: list[DisciplineAlert]
    alerts_to_push: list[DisciplineAlert]
    suppressed_alerts: list[DisciplineAlert]


def assert_no_forbidden_phrases(text: str) -> str:
    """Enforce the anti-human-weakness constraint: forbid any averaging-down wording."""
    for bad in FORBIDDEN_AVERAGING_DOWN_TERMS:
        if bad in text:
            raise ValueError(f"风控文案触发防上头红线，包含违禁词: {bad!r}")
    return text


class DisciplineEngine:
    """Evaluates holdings & watchlist against pre-committed trading discipline rules."""

    def __init__(
        self,
        storage: LocalStorage | None = None,
        adapter: BaseMarketAdapter | None = None,
        portfolio: PortfolioManager | None = None,
    ) -> None:
        self.storage = storage or LocalStorage()
        self.adapter = adapter or AShareAdapter(storage=self.storage)
        self.portfolio = portfolio or PortfolioManager(storage=self.storage)

    def _format_discipline_quote(self, card: PositionRuleCard) -> str:
        logic = card.buy_logic.strip() or "未填写买入逻辑（请及时补录买入理由，无逻辑不持仓）"
        # Scrub any user-typed forbidden words if they ever wrote them in notes
        for bad in FORBIDDEN_AVERAGING_DOWN_TERMS:
            logic = logic.replace(bad, "[违规词已屏蔽]")
        period = card.expected_holding_period.strip() or "未设定"
        notes_part = f" | 纪律备注：{card.notes.strip()}" if card.notes.strip() else ""
        for bad in FORBIDDEN_AVERAGING_DOWN_TERMS:
            notes_part = notes_part.replace(bad, "[违规词已屏蔽]")
        return (
            f"📜 **当初写下的买入逻辑与纪律**：「{logic}」"
            f"（预期周期：{period} | 仓位上限：{card.max_position_pct:.0f}%{notes_part}）"
        )

    def evaluate_position(
        self,
        card: PositionRuleCard,
        bars_df: pd.DataFrame | None = None,
        as_of_date: str | None = None,
    ) -> PositionEvalSnapshot:
        """Evaluate a single holding/watchlist card against latest market bars."""
        end_dt = dt.date.fromisoformat(as_of_date) if as_of_date else dt.date.today()
        lookback_days = max((card.ma_defense_period or 20) * 3, 90)
        start_dt = end_dt - dt.timedelta(days=lookback_days)

        if bars_df is None:
            bars_df = self.adapter.get_daily_bars(
                card.symbol,
                start_date=start_dt.strftime("%Y-%m-%d"),
                end_date=end_dt.strftime("%Y-%m-%d"),
                adjust="qfq",
            )

        if bars_df.empty:
            raise RuntimeError(f"无法获取标的 {card.symbol} ({card.name}) 的行情数据用于风控巡检")

        latest_bar = bars_df.iloc[-1]
        eval_date = str(latest_bar["date"])
        latest_price = float(latest_bar["close"])
        latest_high = float(latest_bar["high"])
        day_pct_chg = float(latest_bar["pct_chg"])

        # Track highest price reached since buy_date
        highest_price = max(float(card.highest_price_since_buy or 0.0), float(card.cost_price or 0.0), latest_high, latest_price)
        if card.buy_date:
            since_buy = bars_df[bars_df["date"] >= card.buy_date]
            if not since_buy.empty:
                highest_price = max(highest_price, float(since_buy["high"].max()))
        if highest_price > float(card.highest_price_since_buy or 0.0) and card.id is not None:
            self.portfolio.update_highest_price(
                card.symbol, highest_price, pool_type=card.pool_type, market=card.market
            )

        cost = float(card.cost_price or 0.0)
        pnl_pct = ((latest_price - cost) / cost * 100.0) if cost > 0 else 0.0
        pnl_amount = (latest_price - cost) * int(card.shares or 0) if cost > 0 else 0.0

        stop_price = card.effective_hard_stop_price()
        safety_cushion_pct: float | None = None
        if stop_price is not None and latest_price > 0:
            safety_cushion_pct = round(((latest_price - stop_price) / latest_price) * 100.0, 2)

        ma_val: float | None = None
        if card.ma_defense_period and card.ma_defense_period > 0 and len(bars_df) >= card.ma_defense_period:
            ma_val = round(float(bars_df["close"].tail(card.ma_defense_period).mean()), 3)

        dd_from_high_pct = (
            round(((highest_price - latest_price) / highest_price) * 100.0, 2)
            if highest_price > 0
            else 0.0
        )

        alerts: list[DisciplineAlert] = []
        disc_quote = self._format_discipline_quote(card)
        display_name = f"{card.name}({card.symbol})" if card.name else card.symbol

        if card.pool_type == "HOLDING":
            # 1. CRITICAL: Hard Stop-Loss Breach
            triggered_hard_stop = False
            if stop_price is not None and latest_price <= stop_price + 1e-9:
                triggered_hard_stop = True
                ma_extra = (
                    f"（同时已失守 MA{card.ma_defense_period} `{ma_val:.2f}` 元）"
                    if (ma_val is not None and latest_price < ma_val)
                    else ""
                )
                title = f"🔴【最高优先级·紧急止损告警】{display_name} 击穿硬止损红线！"
                msg = (
                    f"- **现价**：`{latest_price:.2f}` 元（今日 `{day_pct_chg:+.2f}%`） | **成本价**：`{cost:.2f}` 元（当前浮亏 `{pnl_pct:+.2f}%` / `{pnl_amount:+,.0f}` 元）\n"
                    f"- **触发红线**：现价已跌破预设硬止损价 **`{stop_price:.2f}`** 元！{ma_extra}\n"
                    f"- {disc_quote}\n"
                    f"- ⚠️ **铁律指令**：买入根基已破坏，严禁心存侥幸逆势向下加码，请立即按预设纪律执行止损离场，截断亏损！"
                )
                alerts.append(
                    DisciplineAlert(
                        alert_date=eval_date,
                        market=card.market,
                        symbol=card.symbol,
                        name=card.name,
                        rule_code="HARD_STOP_LOSS",
                        severity="CRITICAL",
                        priority=SEVERITY_PRIORITY["CRITICAL"],
                        title=title,
                        message=assert_no_forbidden_phrases(msg),
                    )
                )

            # 2. HIGH: Moving Average Defense Breakdown (suppressed if Hard Stop-Loss already fired to reduce mobile noise)
            if (not triggered_hard_stop) and ma_val is not None and latest_price < ma_val:
                title = f"🟠【均线破位防守告警】{display_name} 跌破 {card.ma_defense_period} 日防守线"
                msg = (
                    f"- **现价**：`{latest_price:.2f}` 元 | **MA{card.ma_defense_period} 防守位**：`{ma_val:.2f}` 元（偏离 `{((latest_price - ma_val) / ma_val * 100):+.2f}%`）\n"
                    f"- **持仓浮盈亏**：`{pnl_pct:+.2f}%`（`{pnl_amount:+,.0f}` 元）\n"
                    f"- {disc_quote}\n"
                    f"- 🛡️ **纪律提醒**：收盘/现价已失守 MA{card.ma_defense_period} 趋势生命线，严禁违背计划硬扛，请按纪律执行减仓或防守离场。"
                )
                alerts.append(
                    DisciplineAlert(
                        alert_date=eval_date,
                        market=card.market,
                        symbol=card.symbol,
                        name=card.name,
                        rule_code=f"MA{card.ma_defense_period}_BREAKDOWN",
                        severity="HIGH",
                        priority=SEVERITY_PRIORITY["HIGH"],
                        title=title,
                        message=assert_no_forbidden_phrases(msg),
                    )
                )

            # 3. HIGH: Trailing Take-Profit Drawdown (after reaching activation profit threshold)
            peak_profit_pct = ((highest_price - cost) / cost * 100.0) if cost > 0 else 0.0
            if (
                cost > 0
                and card.trailing_drawdown_pct
                and card.trailing_drawdown_pct > 0
                and peak_profit_pct >= card.trailing_min_profit_pct
                and dd_from_high_pct >= card.trailing_drawdown_pct
                and pnl_pct > 0
            ):
                title = f"🟠【移动止盈保护触发】{display_name} 自高点回撤 {dd_from_high_pct:.2f}%"
                msg = (
                    f"- **现价**：`{latest_price:.2f}` 元 | **持仓最高价**：`{highest_price:.2f}` 元（最高曾浮盈 `+{peak_profit_pct:.2f}%`）\n"
                    f"- **当前剩余浮盈**：`+{pnl_pct:.2f}%`（`{pnl_amount:+,.0f}` 元），自高点回撤已达 **`{dd_from_high_pct:.2f}%`**（阈值 `{card.trailing_drawdown_pct:.1f}%`）\n"
                    f"- 💰 **纪律提醒**：拒绝坐过山车把利润坐没，请按移动止盈纪律兑现锁定胜果！"
                )
                alerts.append(
                    DisciplineAlert(
                        alert_date=eval_date,
                        market=card.market,
                        symbol=card.symbol,
                        name=card.name,
                        rule_code="TRAILING_TAKE_PROFIT",
                        severity="HIGH",
                        priority=SEVERITY_PRIORITY["HIGH"] - 2,
                        title=title,
                        message=assert_no_forbidden_phrases(msg),
                    )
                )

            # 4. MEDIUM: Staged Take-Profit Ladder
            if cost > 0 and card.take_profit_tiers:
                matched_tiers = [t for t in card.take_profit_tiers if pnl_pct >= t.profit_pct]
                if matched_tiers:
                    top_tier = max(matched_tiers, key=lambda t: t.profit_pct)
                    sell_shares_hint = int((card.shares * top_tier.sell_ratio) // 100) * 100
                    shares_note = (
                        f"（建议兑现约 `{sell_shares_hint}` 股）" if sell_shares_hint >= 100 else ""
                    )
                    tier_desc = top_tier.to_dict()["label"]
                    title = f"🟢【分批止盈阶梯提醒】{display_name} 浮盈达 +{pnl_pct:.2f}%"
                    msg = (
                        f"- **现价**：`{latest_price:.2f}` 元 | **成本价**：`{cost:.2f}` 元 | **当前浮盈**：**`+{pnl_pct:.2f}%`**（`+{pnl_amount:,.0f}` 元）\n"
                        f"- **命中阶梯**：`{tier_desc}` {shares_note}\n"
                        f"- 🎯 **纪律提醒**：克服贪婪，按阶梯分批落袋锁定确定性利润，剩余底仓可上移保护线顺势持有。"
                    )
                    alerts.append(
                        DisciplineAlert(
                            alert_date=eval_date,
                            market=card.market,
                            symbol=card.symbol,
                            name=card.name,
                            rule_code=f"TIER_TP_{int(top_tier.profit_pct)}",
                            severity="MEDIUM",
                            priority=SEVERITY_PRIORITY["MEDIUM"],
                            title=title,
                            message=assert_no_forbidden_phrases(msg),
                        )
                    )
        else:
            # WATCHLIST defense / breakout observation reminder
            if ma_val is not None and latest_price >= ma_val and day_pct_chg >= 2.0:
                title = f"🔵【观察池异动提醒】{display_name} 站稳 MA{card.ma_defense_period} 且放量走强 ({day_pct_chg:+.2f}%)"
                msg = (
                    f"- **现价**：`{latest_price:.2f}` 元（今日 `{day_pct_chg:+.2f}%`） | **MA{card.ma_defense_period}**：`{ma_val:.2f}` 元\n"
                    f"- {disc_quote}"
                )
                alerts.append(
                    DisciplineAlert(
                        alert_date=eval_date,
                        market=card.market,
                        symbol=card.symbol,
                        name=card.name,
                        rule_code="WATCHLIST_ACTIVE",
                        severity="LOW",
                        priority=SEVERITY_PRIORITY["LOW"],
                        title=title,
                        message=assert_no_forbidden_phrases(msg),
                    )
                )

        return PositionEvalSnapshot(
            card=card,
            eval_date=eval_date,
            latest_price=latest_price,
            day_pct_chg=day_pct_chg,
            pnl_pct=round(pnl_pct, 2),
            pnl_amount=round(pnl_amount, 2),
            effective_stop_price=stop_price,
            safety_cushion_pct=safety_cushion_pct,
            ma_defense_value=ma_val,
            highest_price=round(highest_price, 3),
            drawdown_from_high_pct=dd_from_high_pct,
            alerts=alerts,
        )

    # ------------------------------------------------------------------
    # Same-Day Per-Symbol Per-Severity Deduplication & Patrol Runner
    # ------------------------------------------------------------------
    def is_severity_pushed_on_date(
        self, alert_date: str, market: str, symbol: str, severity: str
    ) -> bool:
        """Check if an alert of the same severity for the same stock was already pushed on alert_date."""
        with self.storage.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM alert_history
                WHERE alert_date = ? AND market = ? AND symbol = ? AND severity = ? AND pushed = 1
                """,
                (alert_date, market, symbol, severity),
            ).fetchone()
            return bool(row and int(row["cnt"]) > 0)

    def record_pushed_alerts(self, alerts: list[DisciplineAlert]) -> int:
        """Persist pushed alerts into `alert_history` so same-day duplicate checks suppress repeats."""
        if not alerts:
            return 0
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        records = [
            (
                a.alert_date,
                a.market,
                a.symbol,
                a.rule_code,
                a.severity,
                a.title,
                a.message,
                1,
                now_iso,
            )
            for a in alerts
        ]
        with self.storage.connect() as conn:
            conn.executemany(
                """
                INSERT INTO alert_history (
                    alert_date, market, symbol, rule_code, severity, title, message, pushed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alert_date, market, symbol, rule_code) DO UPDATE SET
                    severity = excluded.severity,
                    title = excluded.title,
                    message = excluded.message,
                    pushed = 1
                """,
                records,
            )
        return len(records)

    def get_alert_history(self, limit: int = 50) -> pd.DataFrame:
        with self.storage.connect() as conn:
            return pd.read_sql_query(
                """
                SELECT alert_date, symbol, rule_code, severity, title, pushed, created_at
                FROM alert_history
                ORDER BY id DESC
                LIMIT ?
                """,
                conn,
                params=(limit,),
            )

    def run_patrol(
        self,
        pool_type: str | None = "HOLDING",
        as_of_date: str | None = None,
        force_push: bool = False,
    ) -> PatrolReport:
        """Run full risk-control patrol across active portfolio positions with same-day deduplication."""
        cards = self.portfolio.list_positions(
            pool_type=pool_type,  # type: ignore[arg-type]
            active_only=True,
        )
        snapshots: list[PositionEvalSnapshot] = []
        all_alerts: list[DisciplineAlert] = []

        for card in cards:
            snap = self.evaluate_position(card, as_of_date=as_of_date)
            snapshots.append(snap)
            all_alerts.extend(snap.alerts)

        # Sort alerts strictly by priority descending (CRITICAL stop-loss always at the top!)
        all_alerts.sort(key=lambda a: (-a.priority, a.symbol))

        to_push: list[DisciplineAlert] = []
        suppressed: list[DisciplineAlert] = []
        seen_in_batch: set[tuple[str, str, str, str]] = set()

        for alert in all_alerts:
            dedup_key = (alert.alert_date, alert.market, alert.symbol, alert.severity)
            already_pushed = (not force_push) and (
                dedup_key in seen_in_batch
                or self.is_severity_pushed_on_date(
                    alert.alert_date, alert.market, alert.symbol, alert.severity
                )
            )
            if already_pushed:
                alert.dedup_skipped = True
                suppressed.append(alert)
            else:
                seen_in_batch.add(dedup_key)
                to_push.append(alert)

        patrol_dt = (
            snapshots[0].eval_date
            if snapshots
            else (as_of_date or dt.date.today().strftime("%Y-%m-%d"))
        )
        return PatrolReport(
            patrol_date=patrol_dt,
            snapshots=snapshots,
            all_triggered_alerts=all_alerts,
            alerts_to_push=to_push,
            suppressed_alerts=suppressed,
        )
