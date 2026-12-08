"""Phase 3 unit tests: DisciplineEngine, anti-averaging-down guard, priority sorting, and same-day dedup."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.data.storage import LocalStorage
from core.discipline.portfolio import PortfolioManager, PositionRuleCard, TakeProfitTier
from core.discipline.rules import (
    FORBIDDEN_AVERAGING_DOWN_TERMS,
    DisciplineEngine,
    assert_no_forbidden_phrases,
)
from core.notifier.push import PushNotifier


def test_anti_averaging_down_guard_and_stop_loss_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify stop-loss + take-profit alerts, discipline quote injection, priority ordering, and same-day dedup."""
    storage = LocalStorage(db_path=tmp_path / "test_disc.db")
    pm = PortfolioManager(storage=storage)
    engine = DisciplineEngine(storage=storage, portfolio=pm)
    notifier = PushNotifier()

    # 1. Stop-loss breached position (cost 100, 7% stop = 93, absolute stop = 95 -> binding stop = 95.0)
    pm.upsert_position(
        PositionRuleCard(
            symbol="300750",
            name="宁德时代",
            pool_type="HOLDING",
            cost_price=225.00,
            shares=1000,
            buy_date="2026-11-10",
            buy_logic="突破平台跟进，跌破210元生命线无条件认错离场",
            expected_holding_period="2~4周",
            max_position_pct=25.0,
            hard_stop_loss_pct=7.0,     # 209.25
            hard_stop_loss_price=210.0, # Binding tighter stop: 210.00
            ma_defense_period=10,
        )
    )

    # 2. Profitable position hitting 10% take-profit ladder
    pm.upsert_position(
        PositionRuleCard(
            symbol="600519",
            name="贵州茅台",
            pool_type="HOLDING",
            cost_price=1315.00,
            shares=200,
            buy_date="2026-10-16",
            buy_logic="秋季糖酒会回款超预期，底部放量反转",
            expected_holding_period="中线1~3个月",
            max_position_pct=30.0,
            hard_stop_loss_pct=6.0,
            ma_defense_period=20,
            take_profit_tiers=[
                TakeProfitTier(profit_pct=10.0, sell_ratio=0.5, label="盈利达10%减半仓锁定胜果"),
            ],
        )
    )

    def fake_bars(symbol: str, start_date: str, end_date: str, adjust: str = "qfq", use_cache: bool = True):
        dates = pd.date_range("2026-11-15", periods=15, freq="B").strftime("%Y-%m-%d").tolist()
        if symbol == "300750":
            closes = [222.0] * 14 + [201.25]
        else:
            closes = [1460.0] * 14 + [1502.00]
        return pd.DataFrame(
            {
                "date": dates,
                "open": closes,
                "high": [c * 1.01 for c in closes],
                "low": [c * 0.99 for c in closes],
                "close": closes,
                "volume": [2e6] * 15,
                "amount": [4e8] * 15,
                "pct_chg": [-2.21 if symbol == "300750" else 1.15] * 15,
                "turnover": [1.2] * 15,
            }
        )

    monkeypatch.setattr(engine.adapter, "get_daily_bars", fake_bars)

    # First patrol run: 300750 merges MA breakdown into Hard Stop-Loss (1 alert) + 600519 TP tier (1 alert) = 2 clean alerts!
    report1 = engine.run_patrol(pool_type="HOLDING")
    assert len(report1.alerts_to_push) == 2
    assert len(report1.suppressed_alerts) == 0
    assert all(not a.rule_code.endswith("_BREAKDOWN") for a in report1.alerts_to_push)

    # Strict priority ordering: CRITICAL must be #1
    assert report1.alerts_to_push[0].severity == "CRITICAL"
    assert report1.alerts_to_push[0].symbol == "300750"
    assert "突破平台跟进，跌破210元生命线无条件认错离场" in report1.alerts_to_push[0].message

    title, md = notifier.format_patrol_markdown(report1)
    assert "🚨" in title
    # Ensure zero forbidden averaging-down words anywhere in Markdown push
    for term in FORBIDDEN_AVERAGING_DOWN_TERMS:
        assert term not in md

    # Persist push history
    engine.record_pushed_alerts(report1.alerts_to_push)

    # Second patrol run on the same trading day -> 100% deduplicated!
    report2 = engine.run_patrol(pool_type="HOLDING")
    assert len(report2.all_triggered_alerts) == 2
    assert len(report2.alerts_to_push) == 0
    assert len(report2.suppressed_alerts) == 2

    # Verify guard explicitly rejects forbidden words
    with pytest.raises(ValueError):
        assert_no_forbidden_phrases("建议逢低补仓摊低成本")
