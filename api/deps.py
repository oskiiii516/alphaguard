"""Dependency factories connecting FastAPI endpoints thinly to `core/` services."""

from __future__ import annotations

from core.ai_radar.analyzer import AIRadarAnalyzer, HardScreener
from core.data.base import BaseMarketAdapter
from core.data.cn_ashare import AShareAdapter
from core.data.storage import LocalStorage
from core.discipline.intraday_watcher import IntradayWatcher
from core.discipline.portfolio import PortfolioManager
from core.discipline.rules import DisciplineEngine
from core.notifier.push import PushNotifier

_SINGLETON_WATCHER: IntradayWatcher | None = None


def get_storage() -> LocalStorage:
    return LocalStorage()


def get_market_adapter() -> BaseMarketAdapter:
    return AShareAdapter(storage=get_storage())


def get_portfolio_manager() -> PortfolioManager:
    return PortfolioManager(storage=get_storage())


def get_discipline_engine() -> DisciplineEngine:
    storage = get_storage()
    return DisciplineEngine(
        storage=storage,
        adapter=AShareAdapter(storage=storage),
        portfolio=PortfolioManager(storage=storage),
    )


def get_intraday_watcher() -> IntradayWatcher:
    global _SINGLETON_WATCHER
    storage = get_storage()
    if _SINGLETON_WATCHER is None or _SINGLETON_WATCHER.storage.db_path != storage.db_path:
        _SINGLETON_WATCHER = IntradayWatcher(storage=storage)
    return _SINGLETON_WATCHER


def get_hard_screener() -> HardScreener:
    storage = get_storage()
    return HardScreener(adapter=AShareAdapter(storage=storage), storage=storage)


def get_radar_analyzer() -> AIRadarAnalyzer:
    return AIRadarAnalyzer(storage=get_storage())


def get_push_notifier() -> PushNotifier:
    return PushNotifier()
