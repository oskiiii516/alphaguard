"""Discipline & Risk-Control endpoints (`/api/discipline/*`)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import (
    get_discipline_engine,
    get_intraday_watcher,
    get_market_adapter,
    get_portfolio_manager,
    get_push_notifier,
)
from api.schemas import IntradayCheckRequest, PatrolRunRequest, PositionUpsertRequest
from core.data.base import BaseMarketAdapter
from core.discipline.intraday_watcher import IntradayWatcher
from core.discipline.portfolio import PortfolioManager, PositionRuleCard, TakeProfitTier
from core.discipline.rules import DisciplineEngine
from core.notifier.push import PushNotifier

router = APIRouter(prefix="/api/discipline", tags=["discipline"])


def _serialize_card(card: PositionRuleCard) -> dict[str, Any]:
    data = asdict(card)
    data["effective_stop_price"] = card.effective_hard_stop_price()
    data["take_profit_tiers"] = [t.to_dict() for t in card.take_profit_tiers]
    return data


@router.get("/templates")
def get_discipline_templates(
    pm: PortfolioManager = Depends(get_portfolio_manager),
) -> dict[str, Any]:
    """Return built-in 1-click discipline templates and commuter intraday guardrails."""
    return {
        "templates": pm.list_templates(),
        "intraday_guardrails": pm.get_intraday_guardrails(),
    }


@router.get("/positions")
def list_positions(
    pool_type: Literal["HOLDING", "WATCHLIST", "ALL"] = Query(default="ALL"),
    with_snapshot: bool = Query(default=False, description="是否附带最新行情盈亏与安全垫评估"),
    pm: PortfolioManager = Depends(get_portfolio_manager),
    engine: DisciplineEngine = Depends(get_discipline_engine),
) -> dict[str, Any]:
    pool = None if pool_type == "ALL" else pool_type
    cards = pm.list_positions(pool_type=pool, active_only=True)
    items: list[dict[str, Any]] = []

    for c in cards:
        item = _serialize_card(c)
        if with_snapshot:
            try:
                snap = engine.evaluate_position(c)
                item["snapshot"] = {
                    "eval_date": snap.eval_date,
                    "latest_price": snap.latest_price,
                    "day_pct_chg": snap.day_pct_chg,
                    "pnl_pct": snap.pnl_pct,
                    "pnl_amount": snap.pnl_amount,
                    "safety_cushion_pct": snap.safety_cushion_pct,
                    "ma_defense_value": snap.ma_defense_value,
                    "highest_price": snap.highest_price,
                    "drawdown_from_high_pct": snap.drawdown_from_high_pct,
                    "alerts": [asdict(a) for a in snap.alerts],
                }
            except Exception as exc:
                item["snapshot_error"] = str(exc)
        items.append(item)
    return {"count": len(items), "positions": items}


@router.post("/positions")
def upsert_position(
    req: PositionUpsertRequest,
    pm: PortfolioManager = Depends(get_portfolio_manager),
    adapter: BaseMarketAdapter = Depends(get_market_adapter),
) -> dict[str, Any]:
    try:
        clean_symbol = adapter.normalize_symbol(req.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    tiers = (
        [
            TakeProfitTier(profit_pct=t.profit_pct, sell_ratio=t.sell_ratio, label=t.label)
            for t in req.take_profit_tiers
        ]
        if req.take_profit_tiers is not None
        else None
    )

    if req.template_id:
        try:
            overrides = {
                "buy_date": req.buy_date or None,
                "buy_logic": req.buy_logic,
                "expected_holding_period": req.expected_holding_period,
                "max_position_pct": req.max_position_pct,
                "hard_stop_loss_pct": req.hard_stop_loss_pct,
                "hard_stop_loss_price": req.hard_stop_loss_price,
                "ma_defense_period": req.ma_defense_period,
                "take_profit_tiers": tiers,
                "trailing_drawdown_pct": req.trailing_drawdown_pct,
                "trailing_min_profit_pct": req.trailing_min_profit_pct,
                "notes": req.notes,
            }
            card = pm.build_card_from_template(
                template_id=req.template_id,
                symbol=clean_symbol,
                name=req.name,
                pool_type=req.pool_type,
                cost_price=req.cost_price,
                shares=req.shares,
                overrides=overrides,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    else:
        card = PositionRuleCard(
            symbol=clean_symbol,
            name=req.name,
            pool_type=req.pool_type,
            cost_price=req.cost_price,
            shares=req.shares,
            buy_date=req.buy_date,
            buy_logic=req.buy_logic or "",
            expected_holding_period=req.expected_holding_period or "波段2~4周",
            max_position_pct=req.max_position_pct if req.max_position_pct is not None else 20.0,
            hard_stop_loss_pct=(
                req.hard_stop_loss_pct if req.hard_stop_loss_pct is not None else pm.default_stop_pct
            ),
            hard_stop_loss_price=req.hard_stop_loss_price,
            ma_defense_period=(
                req.ma_defense_period if req.ma_defense_period is not None else pm.default_ma_period
            ),
            take_profit_tiers=tiers or [],
            trailing_drawdown_pct=(
                req.trailing_drawdown_pct
                if req.trailing_drawdown_pct is not None
                else pm.default_trailing_dd
            ),
            trailing_min_profit_pct=(
                req.trailing_min_profit_pct if req.trailing_min_profit_pct is not None else 8.0
            ),
            notes=req.notes or "",
        )

    pos_id = pm.upsert_position(card)
    saved = pm.get_position(clean_symbol, pool_type=req.pool_type)
    return {
        "id": pos_id,
        "position": _serialize_card(saved or card),
    }


@router.delete("/positions/{symbol}")
def delete_position(
    symbol: str,
    pool_type: Literal["HOLDING", "WATCHLIST"] = Query(default="HOLDING"),
    pm: PortfolioManager = Depends(get_portfolio_manager),
    adapter: BaseMarketAdapter = Depends(get_market_adapter),
) -> dict[str, Any]:
    clean_symbol = adapter.normalize_symbol(symbol)
    deleted = pm.delete_position(clean_symbol, pool_type=pool_type)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"未找到 {pool_type} 中的标的 {clean_symbol}")
    return {"deleted": True, "symbol": clean_symbol, "pool_type": pool_type}


@router.post("/patrol")
def run_risk_patrol(
    req: PatrolRunRequest,
    engine: DisciplineEngine = Depends(get_discipline_engine),
    notifier: PushNotifier = Depends(get_push_notifier),
) -> dict[str, Any]:
    pool = None if req.pool_type == "ALL" else req.pool_type
    report = engine.run_patrol(
        pool_type=pool,
        as_of_date=req.as_of_date,
        force_push=req.force_push,
    )
    title, md_body = notifier.format_patrol_markdown(report)
    push_info: dict[str, Any] = {"pushed": False, "dry_run": req.dry_run}

    if req.push_notify and report.alerts_to_push:
        p_res = notifier.send_markdown(
            title=title, markdown_body=md_body, dry_run=req.dry_run, print_preview=False
        )
        if p_res.ok:
            engine.record_pushed_alerts(report.alerts_to_push)
        push_info = {
            "pushed": p_res.ok,
            "dry_run": p_res.dry_run,
            "channels_succeeded": p_res.channels_succeeded,
            "errors": p_res.errors,
        }

    return {
        "patrol_date": report.patrol_date,
        "title": title,
        "markdown_preview": md_body,
        "push_result": push_info,
        "alerts_to_push": [asdict(a) for a in report.alerts_to_push],
        "suppressed_alerts": [asdict(a) for a in report.suppressed_alerts],
        "snapshots": [
            {
                "symbol": s.card.symbol,
                "name": s.card.name,
                "pool_type": s.card.pool_type,
                "latest_price": s.latest_price,
                "day_pct_chg": s.day_pct_chg,
                "pnl_pct": s.pnl_pct,
                "pnl_amount": s.pnl_amount,
                "effective_stop_price": s.effective_stop_price,
                "safety_cushion_pct": s.safety_cushion_pct,
                "ma_defense_value": s.ma_defense_value,
            }
            for s in report.snapshots
        ],
    }


@router.post("/intraday-check")
def run_intraday_sentinel_check(
    req: IntradayCheckRequest,
    watcher: IntradayWatcher = Depends(get_intraday_watcher),
) -> dict[str, Any]:
    res = watcher.check_once(
        force_outside_hours=req.force_outside_hours,
        push_notify=req.push_notify,
        dry_run=req.dry_run,
    )
    return {
        "checked_at": res.checked_at,
        "in_trading_session": res.in_trading_session,
        "ma_confirm_unlocked": res.ma_confirm_unlocked,
        "skipped_reason": res.skipped_reason,
        "pushed_count": res.pushed_count,
        "dedup_suppressed_count": res.dedup_suppressed_count,
        "markdown_preview": res.markdown_preview,
        "decision_cards": [asdict(c) for c in res.decision_cards],
    }


@router.get("/alerts")
def list_alert_history(
    limit: int = Query(default=30, ge=1, le=200),
    engine: DisciplineEngine = Depends(get_discipline_engine),
) -> dict[str, Any]:
    df = engine.get_alert_history(limit=limit)
    return {"count": len(df), "alerts": df.to_dict(orient="records")}
