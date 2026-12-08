"""Pluggable quantitative strategy base class and auto-discovery registry."""

from __future__ import annotations

import importlib
import pkgutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import pandas as pd


@dataclass(frozen=True)
class ParamSpec:
    """Metadata schema for a single strategy parameter (auto-rendered by Streamlit UI)."""

    name: str
    label: str
    param_type: str  # "int" | "float" | "bool" | "select"
    default: Any
    min_val: float | int | None = None
    max_val: float | int | None = None
    step: float | int | None = None
    options: list[Any] | None = None
    help_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "type": self.param_type,
            "default": self.default,
            "min": self.min_val,
            "max": self.max_val,
            "step": self.step,
            "options": self.options,
            "help": self.help_text,
        }


class BaseStrategy(ABC):
    """Abstract base class for all AlphaGuard strategies.

    Subclasses placed inside `core/strategy/*.py` are automatically discovered and
    registered into `StrategyRegistry` without touching any UI or CLI code.
    """

    strategy_id: ClassVar[str] = ""
    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    params_schema: ClassVar[list[ParamSpec]] = []

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        # Automatically register concrete subclasses defining a non-empty strategy_id
        if not getattr(cls, "__abstractmethods__", None) and getattr(cls, "strategy_id", ""):
            StrategyRegistry.register(cls)

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        defaults = {spec.name: spec.default for spec in self.params_schema}
        if params:
            for k, v in params.items():
                if k in defaults:
                    defaults[k] = self._cast_param(k, v)
        self.params: dict[str, Any] = defaults

    @classmethod
    def _cast_param(cls, key: str, value: Any) -> Any:
        for spec in cls.params_schema:
            if spec.name == key:
                if spec.param_type == "int":
                    return int(value)
                if spec.param_type == "float":
                    return float(value)
                if spec.param_type == "bool":
                    return bool(value)
                return value
        return value

    @classmethod
    def get_params_schema_dict(cls) -> list[dict[str, Any]]:
        return [spec.to_dict() for spec in cls.params_schema]

    @abstractmethod
    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        """Compute indicators and trading signals on standardized OHLCV DataFrame.

        Returns a copy of `df` with at least:
        - `signal`: int (`1` = buy, `-1` = sell/exit, `0` = hold/neutral)
        - `signal_reason`: str (human-readable trigger explanation)
        - `score`: float (ranking score used when screening Top-N candidates on the latest bar)
        """


class StrategyRegistry:
    """Central plugin registry with automatic module scanning over `core.strategy`."""

    _strategies: ClassVar[dict[str, type[BaseStrategy]]] = {}
    _discovered: ClassVar[bool] = False

    @classmethod
    def register(cls, strategy_cls: type[BaseStrategy]) -> type[BaseStrategy]:
        sid = strategy_cls.strategy_id.strip()
        if not sid:
            raise ValueError(f"Strategy class {strategy_cls.__name__} must define strategy_id")
        cls._strategies[sid] = strategy_cls
        return strategy_cls

    @classmethod
    def discover_plugins(cls, force_reload: bool = False) -> dict[str, type[BaseStrategy]]:
        """Auto-import all `.py` modules in `core/strategy/` so new files self-register."""
        if cls._discovered and not force_reload:
            return dict(cls._strategies)

        pkg_dir = Path(__file__).resolve().parent
        pkg_name = "core.strategy"
        for module_info in pkgutil.iter_modules([str(pkg_dir)]):
            mod_name = module_info.name
            if mod_name.startswith("_") or mod_name == "base":
                continue
            full_name = f"{pkg_name}.{mod_name}"
            if force_reload and full_name in importlib.sys.modules:
                importlib.reload(importlib.sys.modules[full_name])
            else:
                importlib.import_module(full_name)

        cls._discovered = True
        return dict(cls._strategies)

    @classmethod
    def list_strategies(cls) -> list[dict[str, Any]]:
        cls.discover_plugins()
        return [
            {
                "strategy_id": s_cls.strategy_id,
                "name": s_cls.name,
                "description": s_cls.description,
                "params_schema": s_cls.get_params_schema_dict(),
            }
            for s_cls in cls._strategies.values()
        ]

    @classmethod
    def create(cls, strategy_id: str, params: dict[str, Any] | None = None) -> BaseStrategy:
        cls.discover_plugins()
        if strategy_id not in cls._strategies:
            available = ", ".join(sorted(cls._strategies.keys()))
            raise KeyError(f"未找到策略 '{strategy_id}'，当前已注册策略: [{available}]")
        return cls._strategies[strategy_id](params=params)
