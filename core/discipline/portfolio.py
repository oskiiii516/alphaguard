"""Portfolio positions, watchlist, and pre-trade discipline card CRUD backed by SQLite."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any, Literal

from core.config_loader import load_config
from core.data.storage import LocalStorage

PoolType = Literal["HOLDING", "WATCHLIST"]


@dataclass
class TakeProfitTier:
    """Single step in a staged take-profit ladder."""

    profit_pct: float
    sell_ratio: float
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        lbl = self.label or f"盈利达{self.profit_pct:.1f}%分批减仓{int(round(self.sell_ratio * 100))}%"
        return {
            "profit_pct": float(self.profit_pct),
            "sell_ratio": float(self.sell_ratio),
            "label": lbl,
        }


@dataclass
class PositionRuleCard:
    """Complete pre-trade discipline card & active risk-control parameters for a ticker."""

    symbol: str
    name: str = ""
    market: str = "CN"
    pool_type: PoolType = "HOLDING"
    cost_price: float = 0.0
    shares: int = 0
    highest_price_since_buy: float = 0.0
    buy_date: str = ""
    buy_logic: str = ""
    expected_holding_period: str = ""
    max_position_pct: float = 20.0
    hard_stop_loss_pct: float | None = 7.0
    hard_stop_loss_price: float | None = None
    ma_defense_period: int | None = 20
    take_profit_tiers: list[TakeProfitTier] = field(default_factory=list)
    trailing_drawdown_pct: float | None = 5.0
    trailing_min_profit_pct: float = 8.0
    notes: str = ""
    is_active: bool = True
    id: int | None = None

    def effective_hard_stop_price(self) -> float | None:
        """Compute binding hard stop-loss price (tighter/higher of percentage stop vs absolute price)."""
        candidates: list[float] = []
        if self.cost_price > 0 and self.hard_stop_loss_pct is not None and self.hard_stop_loss_pct > 0:
            candidates.append(round(self.cost_price * (1.0 - self.hard_stop_loss_pct / 100.0), 3))
        if self.hard_stop_loss_price is not None and self.hard_stop_loss_price > 0:
            candidates.append(round(float(self.hard_stop_loss_price), 3))
        return max(candidates) if candidates else None


class PortfolioManager:
    """SQLite CRUD manager for holdings, watchlist items, and trading discipline logs."""

    def __init__(self, storage: LocalStorage | None = None) -> None:
        self.storage = storage or LocalStorage()
        disc_cfg = load_config().get("discipline", {})
        self.default_stop_pct = float(disc_cfg.get("default_hard_stop_loss_pct", 7.0))
        self.default_ma_period = int(disc_cfg.get("default_ma_defense_period", 20))
        self.default_trailing_dd = float(disc_cfg.get("default_trailing_drawdown_pct", 5.0))
        raw_tiers = disc_cfg.get("default_take_profit_tiers", [])
        self.default_tiers = [
            TakeProfitTier(
                profit_pct=float(t["profit_pct"]),
                sell_ratio=float(t["sell_ratio"]),
                label=str(t.get("label", "")),
            )
            for t in raw_tiers
        ]

    @staticmethod
    def get_intraday_guardrails() -> dict[str, Any]:
        """Return commuter intraday anti-pitfall guardrails from config.yaml."""
        raw = load_config().get("intraday_guardrails", {})
        return {
            "poll_interval_seconds": int(raw.get("poll_interval_seconds", 180)),
            "trading_sessions": list(
                raw.get("trading_sessions", [["09:30", "11:30"], ["13:00", "15:00"]])
            ),
            "ma_breakdown_confirm_time": str(raw.get("ma_breakdown_confirm_time", "14:45")),
            "max_entry_day_pct_chg": float(raw.get("max_entry_day_pct_chg", 6.5)),
            "forbid_averaging_down": bool(raw.get("forbid_averaging_down", True)),
        }

    @staticmethod
    def list_templates() -> list[dict[str, Any]]:
        """Return built-in one-click discipline templates from config.yaml."""
        raw_map = load_config().get("discipline_templates", {})
        if not isinstance(raw_map, dict):
            return []
        templates: list[dict[str, Any]] = []
        for tid, item in raw_map.items():
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            entry.setdefault("template_id", str(tid))
            templates.append(entry)
        return templates

    def build_card_from_template(
        self,
        template_id: str,
        symbol: str,
        name: str = "",
        pool_type: PoolType = "HOLDING",
        cost_price: float = 0.0,
        shares: int = 0,
        overrides: dict[str, Any] | None = None,
    ) -> PositionRuleCard:
        """Instantiate a PositionRuleCard pre-populated from a built-in discipline template."""
        tpl_map = {t["template_id"]: t for t in self.list_templates()}
        if template_id not in tpl_map:
            available = ", ".join(sorted(tpl_map.keys()))
            raise KeyError(f"未找到纪律模板 '{template_id}'，可用模板: [{available}]")

        tpl = tpl_map[template_id]
        tiers = [
            TakeProfitTier(
                profit_pct=float(t["profit_pct"]),
                sell_ratio=float(t["sell_ratio"]),
                label=str(t.get("label", "")),
            )
            for t in tpl.get("take_profit_tiers", [])
        ]
        card = PositionRuleCard(
            symbol=symbol,
            name=name,
            pool_type=pool_type,
            cost_price=cost_price,
            shares=shares,
            buy_date=dt.date.today().strftime("%Y-%m-%d"),
            buy_logic=str(tpl.get("buy_logic_template", "")),
            expected_holding_period=str(tpl.get("expected_holding_period", "波段2~4周")),
            max_position_pct=float(tpl.get("max_position_pct", 20.0)),
            hard_stop_loss_pct=float(tpl.get("hard_stop_loss_pct", self.default_stop_pct)),
            ma_defense_period=int(tpl.get("ma_defense_period", self.default_ma_period)),
            take_profit_tiers=tiers,
            trailing_drawdown_pct=float(
                tpl.get("trailing_drawdown_pct", self.default_trailing_dd)
            ),
            trailing_min_profit_pct=float(tpl.get("trailing_min_profit_pct", 8.0)),
            notes=f"套用模板：{tpl.get('name', template_id)}",
        )
        if overrides:
            for k, v in overrides.items():
                if v is not None and hasattr(card, k):
                    setattr(card, k, v)
        return card

    def upsert_position(self, card: PositionRuleCard) -> int:
        """Create or update a holding/watchlist position and its discipline rules."""
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        tiers = card.take_profit_tiers if card.take_profit_tiers else self.default_tiers
        tiers_json = json.dumps([t.to_dict() for t in tiers], ensure_ascii=False)
        highest = max(float(card.highest_price_since_buy or 0.0), float(card.cost_price or 0.0))
        buy_dt = card.buy_date or dt.date.today().strftime("%Y-%m-%d")

        with self.storage.connect() as conn:
            conn.execute(
                """
                INSERT INTO portfolio_positions (
                    market, symbol, name, pool_type, cost_price, shares,
                    highest_price_since_buy, buy_date, buy_logic, expected_holding_period,
                    max_position_pct, hard_stop_loss_pct, hard_stop_loss_price,
                    ma_defense_period, take_profit_tiers_json, trailing_drawdown_pct,
                    trailing_min_profit_pct, notes, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market, symbol, pool_type) DO UPDATE SET
                    name = excluded.name,
                    cost_price = excluded.cost_price,
                    shares = excluded.shares,
                    highest_price_since_buy = MAX(portfolio_positions.highest_price_since_buy, excluded.highest_price_since_buy),
                    buy_date = excluded.buy_date,
                    buy_logic = excluded.buy_logic,
                    expected_holding_period = excluded.expected_holding_period,
                    max_position_pct = excluded.max_position_pct,
                    hard_stop_loss_pct = excluded.hard_stop_loss_pct,
                    hard_stop_loss_price = excluded.hard_stop_loss_price,
                    ma_defense_period = excluded.ma_defense_period,
                    take_profit_tiers_json = excluded.take_profit_tiers_json,
                    trailing_drawdown_pct = excluded.trailing_drawdown_pct,
                    trailing_min_profit_pct = excluded.trailing_min_profit_pct,
                    notes = excluded.notes,
                    is_active = excluded.is_active,
                    updated_at = excluded.updated_at
                """,
                (
                    card.market,
                    card.symbol,
                    card.name,
                    card.pool_type,
                    float(card.cost_price),
                    int(card.shares),
                    highest,
                    buy_dt,
                    card.buy_logic,
                    card.expected_holding_period,
                    float(card.max_position_pct),
                    card.hard_stop_loss_pct,
                    card.hard_stop_loss_price,
                    card.ma_defense_period,
                    tiers_json,
                    card.trailing_drawdown_pct,
                    float(card.trailing_min_profit_pct),
                    card.notes,
                    1 if card.is_active else 0,
                    now_iso,
                    now_iso,
                ),
            )
            row = conn.execute(
                "SELECT id FROM portfolio_positions WHERE market = ? AND symbol = ? AND pool_type = ?",
                (card.market, card.symbol, card.pool_type),
            ).fetchone()
            return int(row["id"])

    def list_positions(
        self,
        pool_type: PoolType | None = None,
        active_only: bool = True,
        market: str = "CN",
    ) -> list[PositionRuleCard]:
        clauses = ["market = ?"]
        params: list[Any] = [market]
        if pool_type is not None:
            clauses.append("pool_type = ?")
            params.append(pool_type)
        if active_only:
            clauses.append("is_active = 1")

        where_sql = " AND ".join(clauses)
        with self.storage.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM portfolio_positions WHERE {where_sql} ORDER BY pool_type ASC, symbol ASC",
                params,
            ).fetchall()
        return [self._row_to_card(r) for r in rows]

    def get_position(
        self, symbol: str, pool_type: PoolType = "HOLDING", market: str = "CN"
    ) -> PositionRuleCard | None:
        with self.storage.connect() as conn:
            row = conn.execute(
                "SELECT * FROM portfolio_positions WHERE market = ? AND symbol = ? AND pool_type = ?",
                (market, symbol, pool_type),
            ).fetchone()
        return self._row_to_card(row) if row else None

    def update_highest_price(
        self, symbol: str, new_high: float, pool_type: PoolType = "HOLDING", market: str = "CN"
    ) -> None:
        now_iso = dt.datetime.now().isoformat(timespec="seconds")
        with self.storage.connect() as conn:
            conn.execute(
                """
                UPDATE portfolio_positions
                SET highest_price_since_buy = MAX(highest_price_since_buy, ?),
                    updated_at = ?
                WHERE market = ? AND symbol = ? AND pool_type = ?
                """,
                (float(new_high), now_iso, market, symbol, pool_type),
            )

    def delete_position(
        self, symbol: str, pool_type: PoolType = "HOLDING", market: str = "CN"
    ) -> bool:
        with self.storage.connect() as conn:
            cur = conn.execute(
                "DELETE FROM portfolio_positions WHERE market = ? AND symbol = ? AND pool_type = ?",
                (market, symbol, pool_type),
            )
            return cur.rowcount > 0

    @staticmethod
    def _row_to_card(row: Any) -> PositionRuleCard:
        raw_tiers = json.loads(row["take_profit_tiers_json"] or "[]")
        tiers = [
            TakeProfitTier(
                profit_pct=float(t["profit_pct"]),
                sell_ratio=float(t["sell_ratio"]),
                label=str(t.get("label", "")),
            )
            for t in raw_tiers
        ]
        return PositionRuleCard(
            id=int(row["id"]),
            market=str(row["market"]),
            symbol=str(row["symbol"]),
            name=str(row["name"]),
            pool_type=row["pool_type"],
            cost_price=float(row["cost_price"]),
            shares=int(row["shares"]),
            highest_price_since_buy=float(row["highest_price_since_buy"]),
            buy_date=str(row["buy_date"]),
            buy_logic=str(row["buy_logic"]),
            expected_holding_period=str(row["expected_holding_period"]),
            max_position_pct=float(row["max_position_pct"]),
            hard_stop_loss_pct=(
                float(row["hard_stop_loss_pct"]) if row["hard_stop_loss_pct"] is not None else None
            ),
            hard_stop_loss_price=(
                float(row["hard_stop_loss_price"])
                if row["hard_stop_loss_price"] is not None
                else None
            ),
            ma_defense_period=(
                int(row["ma_defense_period"]) if row["ma_defense_period"] is not None else None
            ),
            take_profit_tiers=tiers,
            trailing_drawdown_pct=(
                float(row["trailing_drawdown_pct"])
                if row["trailing_drawdown_pct"] is not None
                else None
            ),
            trailing_min_profit_pct=float(row["trailing_min_profit_pct"] or 8.0),
            notes=str(row["notes"] or ""),
            is_active=bool(row["is_active"]),
        )
