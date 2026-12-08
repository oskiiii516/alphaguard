"""AlphaGuard Unified Command-Line Interface (`main_cli.py`).

Supports headless execution for data sync, portfolio management, risk-control patrol,
strategy backtesting, and post-market AI radar scanning.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.backtest.engine import AShareBacktestEngine
from core.data.cn_ashare import AShareAdapter
from core.data.storage import LocalStorage
from core.discipline.portfolio import PortfolioManager, PositionRuleCard, TakeProfitTier
from core.discipline.rules import DisciplineEngine
from core.notifier.push import PushNotifier
from core.strategy.base import StrategyRegistry


def cmd_sync(args: argparse.Namespace) -> int:
    storage = LocalStorage()
    adapter = AShareAdapter(storage=storage)
    end_str = args.end or dt.date.today().strftime("%Y-%m-%d")
    start_str = args.start or (dt.date.today() - dt.timedelta(days=180)).strftime("%Y-%m-%d")

    if args.universe:
        uni = adapter.get_stock_list(force_refresh=True)
        print(f"[SYNC] 已刷新全市场 A 股列表缓存: 共 {len(uni)} 只标的")

    for sym in args.symbols:
        df = adapter.get_daily_bars(sym, start_date=start_str, end_date=end_str, adjust="qfq")
        print(f"[SYNC] {sym}: 总行数={len(df)}, meta={adapter.last_fetch_meta}")
    return 0


def cmd_portfolio(args: argparse.Namespace) -> int:
    pm = PortfolioManager()
    if args.sub_action == "add":
        tiers: list[TakeProfitTier] = []
        if args.tp1_pct and args.tp1_pct > 0:
            tiers.append(TakeProfitTier(profit_pct=args.tp1_pct, sell_ratio=0.33))
        if args.tp2_pct and args.tp2_pct > 0:
            tiers.append(TakeProfitTier(profit_pct=args.tp2_pct, sell_ratio=0.50))

        card = PositionRuleCard(
            symbol=args.symbol,
            name=args.name or "",
            pool_type=args.pool,
            cost_price=args.cost,
            shares=args.shares,
            buy_date=args.buy_date or dt.date.today().strftime("%Y-%m-%d"),
            buy_logic=args.logic or "",
            expected_holding_period=args.period or "波段2~4周",
            max_position_pct=args.max_pos,
            hard_stop_loss_pct=args.stop_pct,
            hard_stop_loss_price=args.stop_price,
            ma_defense_period=args.ma_defense,
            take_profit_tiers=tiers,
            trailing_drawdown_pct=args.trailing_dd,
            notes=args.notes or "",
        )
        pid = pm.upsert_position(card)
        print(
            f"[PORTFOLIO] 已保存 {card.pool_type} 标的: {card.name}({card.symbol}), ID={pid}, "
            f"有效硬止损价={card.effective_hard_stop_price()}"
        )
        return 0

    if args.sub_action == "list":
        cards = pm.list_positions(pool_type=None, active_only=False)
        if not cards:
            print("[PORTFOLIO] 当前暂无持仓或观察标的。")
            return 0
        print(f"{'池类型':<10} {'代码':<8} {'名称':<10} {'成本价':>8} {'股数':>7} {'硬止损价':>9} {'防守均线':>8} {'买入逻辑'}")
        print("-" * 88)
        for c in cards:
            sp = c.effective_hard_stop_price()
            sp_str = f"{sp:.2f}" if sp else "-"
            ma_str = f"MA{c.ma_defense_period}" if c.ma_defense_period else "-"
            print(
                f"{c.pool_type:<10} {c.symbol:<8} {c.name:<10} {c.cost_price:>8.2f} "
                f"{c.shares:>7d} {sp_str:>9} {ma_str:>8} {c.buy_logic}"
            )
        return 0

    if args.sub_action == "delete":
        deleted = pm.delete_position(args.symbol, pool_type=args.pool)
        print(f"[PORTFOLIO] 删除 {args.pool} {args.symbol}: {'成功' if deleted else '未找到记录'}")
        return 0

    return 1


def cmd_patrol(args: argparse.Namespace) -> int:
    engine = DisciplineEngine()
    notifier = PushNotifier()
    pool = None if args.pool == "ALL" else args.pool
    report = engine.run_patrol(
        pool_type=pool,
        as_of_date=args.date,
        force_push=args.force,
    )

    print(
        f"[PATROL] 巡检完成 (日期={report.patrol_date}) | 扫描标的={len(report.snapshots)} | "
        f"触发告警总数={len(report.all_triggered_alerts)} | "
        f"本次待推送={len(report.alerts_to_push)} | 同日去重拦截={len(report.suppressed_alerts)}"
    )

    if not report.alerts_to_push and not args.always_notify:
        print("[PATROL] 无新增未推送风控告警（均在安全垫内或今日同级别已推送去重），本次跳过刷屏推送。")
        return 0

    title, md_body = notifier.format_patrol_markdown(report)
    push_res = notifier.send_markdown(title=title, markdown_body=md_body, dry_run=args.dry_run)

    if push_res.ok and report.alerts_to_push:
        recorded = engine.record_pushed_alerts(report.alerts_to_push)
        print(f"[PATROL] 已记录 {recorded} 条当日告警推送日志（同一交易日同股同级别不再重复推送）。")
    if push_res.errors:
        print(f"[PATROL] 部分推送通道异常: {push_res.errors}")
        return 1
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    adapter = AShareAdapter()
    end_str = args.end or dt.date.today().strftime("%Y-%m-%d")
    df = adapter.get_daily_bars(args.symbol, start_date=args.start, end_date=end_str, adjust="qfq")
    bm_df = adapter.get_index_daily_bars("000300", start_date=args.start, end_date=end_str)
    strat = StrategyRegistry.create(args.strategy)
    bt = AShareBacktestEngine()
    res = bt.run(df, strategy=strat, symbol=args.symbol, benchmark_df=bm_df)
    print(f"[BACKTEST] {args.symbol} | 策略: {res.strategy_name}")
    for k, v in res.metrics.items():
        print(f"  - {k}: {v}")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    """Hook for Phase 4 Hard Screener + AI Risk Radar pipeline."""
    try:
        from core.ai_radar.analyzer import run_daily_screener_and_radar
    except ImportError:
        print("[SCAN] AI 舆情排雷模块将在 Phase 4 实现并激活。")
        return 0

    return run_daily_screener_and_radar(
        strategy_id=args.strategy,
        top_n=args.top_n,
        push_notify=args.push,
        dry_run=args.dry_run,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alphaguard",
        description="AlphaGuard A股量化复盘、纪律风控与AI排雷命令行工作台",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. sync
    p_sync = sub.add_parser("sync", help="增量同步个股行情与全市场快照到本地 SQLite")
    p_sync.add_argument("--symbols", nargs="*", default=["600519", "300750"], help="股票代码列表")
    p_sync.add_argument("--start", default=None, help="起始日期 YYYY-MM-DD")
    p_sync.add_argument("--end", default=None, help="结束日期 YYYY-MM-DD")
    p_sync.add_argument("--universe", action="store_true", help="同时刷新全A股实时代码与成交额池")
    p_sync.set_defaults(func=cmd_sync)

    # 2. portfolio
    p_port = sub.add_parser("portfolio", help="管理持仓股与观察池交易纪律卡")
    port_sub = p_port.add_subparsers(dest="sub_action", required=True)

    p_add = port_sub.add_parser("add", help="新增或更新持仓/观察纪律卡")
    p_add.add_argument("--symbol", required=True, help="6位股票代码")
    p_add.add_argument("--name", default="", help="股票名称")
    p_add.add_argument("--pool", choices=["HOLDING", "WATCHLIST"], default="HOLDING")
    p_add.add_argument("--cost", type=float, default=0.0, help="持仓成本价")
    p_add.add_argument("--shares", type=int, default=0, help="持仓股数")
    p_add.add_argument("--buy-date", default="", help="买入日期 YYYY-MM-DD")
    p_add.add_argument("--logic", default="", help="买入逻辑与交易计划")
    p_add.add_argument("--period", default="波段2~4周", help="预期持仓周期")
    p_add.add_argument("--max-pos", type=float, default=20.0, help="单票仓位上限(%%)")
    p_add.add_argument("--stop-pct", type=float, default=7.0, help="硬止损百分比(%%)")
    p_add.add_argument("--stop-price", type=float, default=None, help="指定硬止损绝对价格")
    p_add.add_argument("--ma-defense", type=int, default=20, help="破位防守均线周期(如5/10/20)")
    p_add.add_argument("--tp1-pct", type=float, default=10.0, help="第一档止盈比例(%%)")
    p_add.add_argument("--tp2-pct", type=float, default=20.0, help="第二档止盈比例(%%)")
    p_add.add_argument("--trailing-dd", type=float, default=5.0, help="移动止盈最高点回撤比例(%%)")
    p_add.add_argument("--notes", default="", help="附加纪律备注")

    port_sub.add_parser("list", help="列出全部持仓与观察纪律卡")

    p_del = port_sub.add_parser("delete", help="删除指定纪律卡")
    p_del.add_argument("--symbol", required=True)
    p_del.add_argument("--pool", choices=["HOLDING", "WATCHLIST"], default="HOLDING")
    p_port.set_defaults(func=cmd_portfolio)

    # 3. patrol
    p_patrol = sub.add_parser("patrol", help="一键运行纪律执行官风控巡检并推送手机")
    p_patrol.add_argument("--pool", choices=["HOLDING", "WATCHLIST", "ALL"], default="ALL")
    p_patrol.add_argument("--date", default=None, help="巡检基准日期 YYYY-MM-DD (默认最新交易日)")
    p_patrol.add_argument("--dry-run", action="store_true", help="仅在终端预览 Markdown 推送内容")
    p_patrol.add_argument("--force", action="store_true", help="忽略当日去重记录强制重新推送")
    p_patrol.add_argument("--always-notify", action="store_true", help="即使无告警也发送平安日报")
    p_patrol.set_defaults(func=cmd_patrol)

    # 4. backtest
    p_bt = sub.add_parser("backtest", help="命令行运行单标的 A 股回测")
    p_bt.add_argument("--symbol", required=True)
    p_bt.add_argument("--strategy", default="ma_trend")
    p_bt.add_argument("--start", default="2026-01-01")
    p_bt.add_argument("--end", default=None)
    p_bt.set_defaults(func=cmd_backtest)

    # 5. scan (Phase 4 integration)
    p_scan = sub.add_parser("scan", help="运行盘后硬指标初筛 + AI 舆情排雷")
    p_scan.add_argument("--strategy", default="volume_breakout")
    p_scan.add_argument("--top-n", type=int, default=5)
    p_scan.add_argument("--push", action="store_true")
    p_scan.add_argument("--dry-run", action="store_true")
    p_scan.set_defaults(func=cmd_scan)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
