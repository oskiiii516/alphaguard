"""Phase 5A FastAPI & IntradayWatcher unit and integration tests (`tests/test_api.py`)."""

from __future__ import annotations

import datetime as dt
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.main import app
from core.data.storage import LocalStorage
from core.discipline.intraday_watcher import IntradayWatcher
from core.discipline.portfolio import PortfolioManager


@pytest.fixture()
def isolated_api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Create a TestClient backed by an isolated SQLite DB seeded with real cached bars if available."""
    test_db = tmp_path / "test_api_5a.db"
    prod_db = PROJECT_ROOT / "data_store" / "alphaguard.db"
    if prod_db.exists():
        shutil.copy2(prod_db, test_db)
        storage = LocalStorage(db_path=test_db)
        with storage.connect() as conn:
            conn.execute("DELETE FROM portfolio_positions")
            conn.execute("DELETE FROM alert_history")
    else:
        LocalStorage(db_path=test_db)

    monkeypatch.setenv("ALPHAGUARD_DB_PATH", str(test_db))
    monkeypatch.setenv("APP_API_TOKEN", "alphaguard-secret-token-2026")
    return TestClient(app)


def test_health_and_x_app_token_authentication(isolated_api_client: TestClient) -> None:
    """1. Verify public /api/health and strict 401 enforcement on missing/wrong X-App-Token."""
    # Health probe requires no token
    r_health = isolated_api_client.get("/api/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "ok"
    assert body["auth_required"] is True

    # Missing X-App-Token -> 401
    r_no_token = isolated_api_client.get("/api/discipline/templates")
    assert r_no_token.status_code == 401

    # Wrong X-App-Token -> 401
    r_bad_token = isolated_api_client.get(
        "/api/discipline/templates", headers={"X-App-Token": "wrong-token"}
    )
    assert r_bad_token.status_code == 401

    # Valid X-App-Token -> 200
    r_ok = isolated_api_client.get(
        "/api/discipline/templates",
        headers={"X-App-Token": "alphaguard-secret-token-2026"},
    )
    assert r_ok.status_code == 200


def test_discipline_templates_and_guardrails_endpoint(isolated_api_client: TestClient) -> None:
    """2. Verify GET /api/discipline/templates returns all 3 templates & commuter guardrails."""
    headers = {"X-App-Token": "alphaguard-secret-token-2026"}
    resp = isolated_api_client.get("/api/discipline/templates", headers=headers)
    assert resp.status_code == 200
    data = resp.json()

    tpl_ids = {t["template_id"] for t in data["templates"]}
    assert {"trend_pullback", "bottom_breakout", "theme_ma5_defense"}.issubset(tpl_ids)

    gr = data["intraday_guardrails"]
    assert gr["poll_interval_seconds"] == 180
    assert gr["ma_breakdown_confirm_time"] == "14:45"
    assert gr["max_entry_day_pct_chg"] == pytest.approx(6.5)
    assert gr["forbid_averaging_down"] is True


def test_positions_crud_one_click_template_and_patrol(isolated_api_client: TestClient) -> None:
    """3. Verify creating position from 1-click template, reading snapshot, patrol, and deletion."""
    headers = {"X-App-Token": "alphaguard-secret-token-2026"}

    # Create holding via 1-click 'trend_pullback' template on 600519
    r_create = isolated_api_client.post(
        "/api/discipline/positions",
        headers=headers,
        json={
            "symbol": "600519",
            "name": "贵州茅台",
            "pool_type": "HOLDING",
            "template_id": "trend_pullback",
            "cost_price": 1315.0,
            "shares": 200,
            "buy_date": "2026-10-16",
        },
    )
    assert r_create.status_code == 200
    pos = r_create.json()["position"]
    assert pos["symbol"] == "600519"
    assert pos["ma_defense_period"] == 20
    assert pos["hard_stop_loss_pct"] == 6.0
    assert pos["max_position_pct"] == 25.0
    assert "缩量回踩MA20" in pos["buy_logic"]

    # Read back with live snapshot
    r_list = isolated_api_client.get(
        "/api/discipline/positions?pool_type=HOLDING&with_snapshot=true", headers=headers
    )
    assert r_list.status_code == 200
    listed = r_list.json()
    assert listed["count"] == 1
    assert "snapshot" in listed["positions"][0]
    assert listed["positions"][0]["snapshot"]["latest_price"] > 0

    # Trigger risk patrol endpoint
    r_patrol = isolated_api_client.post(
        "/api/discipline/patrol",
        headers=headers,
        json={"pool_type": "HOLDING", "push_notify": False, "dry_run": True},
    )
    assert r_patrol.status_code == 200
    p_data = r_patrol.json()
    assert len(p_data["snapshots"]) == 1
    assert "贵州茅台" in p_data["markdown_preview"]

    # Delete position
    r_del = isolated_api_client.delete(
        "/api/discipline/positions/600519?pool_type=HOLDING", headers=headers
    )
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True


def test_intraday_watcher_commuter_guardrails_1445_and_65pct_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """4. Verify IntradayWatcher trading hours, pre-14:45 MA suppression, immediate hard stop, and 6.5% chase cap."""
    storage = LocalStorage(db_path=tmp_path / "test_watcher.db")
    pm = PortfolioManager(storage=storage)

    # Stock A (HOLDING): Breached Hard Stop-Loss (cost 100, stop 6% = 94.0, current 92.0) -> immediate alert anytime!
    pm.upsert_position(
        pm.build_card_from_template("trend_pullback", "300750", "宁德时代", "HOLDING", cost_price=100.0, shares=500)
    )
    # Stock B (HOLDING): Above Hard Stop (cost 100, stop 94.0), but below MA20 (MA20=101.5, current=98.0) -> wait for 14:45!
    pm.upsert_position(
        pm.build_card_from_template("trend_pullback", "600036", "招商银行", "HOLDING", cost_price=100.0, shares=1000)
    )
    # Stock C (WATCHLIST): Surging +8.2% (> 6.5% cap) -> blocked by anti-chasing lock!
    pm.upsert_position(
        pm.build_card_from_template("theme_ma5_defense", "300394", "天孚通信", "WATCHLIST")
    )

    clock = {"now": dt.datetime(2026, 12, 8, 12, 15, 0)}  # Lunch break (non-trading session)
    watcher = IntradayWatcher(storage=storage, portfolio=pm, now_fn=lambda: clock["now"])

    def fake_bars(symbol: str, start_date: str, end_date: str, adjust: str = "qfq", use_cache: bool = True):
        dates = pd.date_range("2026-11-10", periods=21, freq="B").strftime("%Y-%m-%d").tolist()
        if symbol == "300750":
            closes = [102.0] * 20 + [92.0]
            pct = -4.5
        elif symbol == "600036":
            closes = [102.0] * 20 + [98.0]  # MA20 > 98.0, but 98.0 > hard stop 94.0
            pct = -1.8
        else:
            closes = [100.0] * 20 + [108.2]
            pct = 8.2  # Exceeds +6.5% entry cap!
        return pd.DataFrame(
            {
                "date": dates,
                "open": closes,
                "high": closes,
                "low": closes,
                "close": closes,
                "volume": [1e6] * 21,
                "amount": [1e8] * 21,
                "pct_chg": [pct] * 21,
                "turnover": [2.0] * 21,
            }
        )

    monkeypatch.setattr(watcher.engine.adapter, "get_daily_bars", fake_bars)

    # Case 1: 12:15 lunch break -> skipped automatically when force_outside_hours=False
    res_lunch = watcher.check_once(force_outside_hours=False)
    assert res_lunch.in_trading_session is False
    assert res_lunch.decision_cards == []

    # Case 2: 10:30 AM morning trading session (pre-14:45)
    clock["now"] = dt.datetime(2026, 12, 8, 10, 30, 0)
    res_morning = watcher.check_once(force_outside_hours=False, push_notify=True, dry_run=True)
    assert res_morning.in_trading_session is True
    assert res_morning.ma_confirm_unlocked is False

    by_sym = {c.symbol: c for c in res_morning.decision_cards}
    # Hard stop-loss pushes immediately at 10:30!
    assert by_sym["300750"].severity == "CRITICAL"
    assert by_sym["300750"].should_push is True
    assert "结论：立即按纪律止损离场" in by_sym["300750"].action_headline

    # MA20 breakdown is held back before 14:45!
    assert by_sym["600036"].severity == "SUPPRESSED"
    assert by_sym["600036"].should_push is False
    assert "14:45" in by_sym["600036"].suppression_reason

    # Watchlist +8.2% is blocked by 6.5% anti-chasing lock!
    assert by_sym["300394"].severity == "SUPPRESSED"
    assert by_sym["300394"].should_push is False
    assert "6.5%" in by_sym["300394"].suppression_reason

    # Case 3: 14:50 PM tail-session confirmation (>= 14:45) -> 600036 MA20 breakdown unlocks & pushes, while 300750 is deduplicated!
    clock["now"] = dt.datetime(2026, 12, 8, 14, 50, 0)
    res_tail = watcher.check_once(force_outside_hours=False, push_notify=True, dry_run=True)
    assert res_tail.ma_confirm_unlocked is True
    by_sym_tail = {c.symbol: c for c in res_tail.decision_cards}
    assert by_sym_tail["600036"].severity == "HIGH"
    assert by_sym_tail["600036"].should_push is True
    assert "14:50尾盘确认失守MA20" in by_sym_tail["600036"].action_headline
    assert by_sym_tail["300750"].should_push is False  # Deduplicated from 10:30 push!


def test_market_kline_bars_strategies_and_backtest_api(isolated_api_client: TestClient) -> None:
    """5. Verify /api/market/strategies, /api/market/bars/{symbol}, /api/market/backtest, and /api/system/status."""
    headers = {"X-App-Token": "alphaguard-secret-token-2026"}

    # Strategies auto-discovery
    r_strat = isolated_api_client.get("/api/market/strategies", headers=headers)
    assert r_strat.status_code == 200
    s_ids = {s["strategy_id"] for s in r_strat.json()["strategies"]}
    assert {"ma_trend", "volume_breakout"}.issubset(s_ids)

    # K-line bars with MAs and strategy signals
    r_bars = isolated_api_client.get(
        "/api/market/bars/600519?start_date=2026-10-01&end_date=2026-12-08&strategy_id=ma_trend",
        headers=headers,
    )
    assert r_bars.status_code == 200
    b_data = r_bars.json()
    assert b_data["symbol"] == "600519"
    assert b_data["count"] > 20
    sample_bar = b_data["bars"][-1]
    for col in ("date", "open", "high", "low", "close", "ma5", "ma20", "signal"):
        assert col in sample_bar

    # Native A-Share backtest endpoint
    r_bt = isolated_api_client.post(
        "/api/market/backtest",
        headers=headers,
        json={
            "symbol": "600519",
            "stock_name": "贵州茅台",
            "strategy_id": "volume_breakout",
            "start_date": "2026-01-01",
            "end_date": "2026-12-08",
            "initial_cash": 200000.0,
        },
    )
    assert r_bt.status_code == 200
    bt_data = r_bt.json()
    assert bt_data["symbol"] == "600519"
    assert "total_return_pct" in bt_data["metrics"]
    assert "max_drawdown_pct" in bt_data["metrics"]
    assert len(bt_data["equity_curve"]) > 100

    # System status endpoint
    r_sys = isolated_api_client.get("/api/system/status", headers=headers)
    assert r_sys.status_code == 200
    assert r_sys.json()["auth_enabled"] is True
    assert "intraday_watcher" in r_sys.json()
