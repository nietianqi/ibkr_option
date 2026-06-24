from __future__ import annotations

from dataclasses import fields
from datetime import date, datetime
from pathlib import Path
from typing import Any, TypeVar
import tomllib

from .exceptions import ConfigError
from .models import (
    SUPPORTED_STRUCTURES,
    BotConfig,
    EventConfig,
    ExecutionConfig,
    FilterConfig,
    RiskConfig,
    StrategyConfig,
)

T = TypeVar("T")


def load_config(path: str | Path) -> BotConfig:
    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise ConfigError(f"Config file does not exist: {config_path}")

    with config_path.open("rb") as file:
        raw = tomllib.load(file)

    base_dir = config_path.parent.parent if config_path.parent.name == "config" else config_path.parent

    execution = _load_dataclass(ExecutionConfig, raw.get("execution", {}))
    execution = ExecutionConfig(
        **{
            **execution.__dict__,
            "journal_db_path": _resolve_data_path(base_dir, execution.journal_db_path),
            "event_log_path": _resolve_data_path(base_dir, execution.event_log_path),
        }
    )
    strategy = _load_dataclass(StrategyConfig, raw.get("strategy", {}))
    filters_config = _load_dataclass(FilterConfig, raw.get("filters", {}))
    risk = _load_dataclass(RiskConfig, raw.get("risk", {}))
    events_config = _load_event_config(raw.get("events", {}))

    config = BotConfig(
        strategy=strategy,
        filters=filters_config,
        risk=risk,
        execution=execution,
        events=events_config,
    )
    validate_config(config)
    return config


def validate_config(config: BotConfig) -> None:
    if config.execution.trading_mode.lower() != "paper":
        raise ConfigError("Only trading_mode='paper' is supported by this MVP.")
    if config.execution.allow_live_trading:
        raise ConfigError("allow_live_trading must remain false in this MVP.")
    if config.execution.order_type.upper() != "LIMIT":
        raise ConfigError("Only LIMIT orders are supported.")
    if not config.execution.use_combo_order:
        raise ConfigError("use_combo_order must be true; naked legs are forbidden.")
    if not config.strategy.no_0dte:
        raise ConfigError("no_0dte must be true in the MVP.")
    if config.strategy.allow_naked_options:
        raise ConfigError("allow_naked_options must be false.")
    if config.strategy.allow_martingale:
        raise ConfigError("allow_martingale must be false.")
    if config.strategy.min_dte < 1 or config.strategy.max_dte < config.strategy.min_dte:
        raise ConfigError("Invalid DTE range.")
    if config.strategy.min_spread_width <= 0:
        raise ConfigError("min_spread_width must be positive.")
    if config.strategy.max_spread_width < config.strategy.min_spread_width:
        raise ConfigError("Invalid spread width range.")
    if config.strategy.max_open_units < 1:
        raise ConfigError("max_open_units must be at least 1.")
    if not config.strategy.structures:
        raise ConfigError("At least one strategy structure must be enabled.")
    unknown = [item for item in config.strategy.structures if item not in SUPPORTED_STRUCTURES]
    if unknown:
        raise ConfigError(f"Unsupported strategy structures: {unknown}. Allowed: {list(SUPPORTED_STRUCTURES)}")
    if config.strategy.entry_quantity != 1:
        raise ConfigError("entry_quantity must be 1 for the unitized MVP.")
    if config.strategy.max_new_entries_per_iteration != 1:
        raise ConfigError("max_new_entries_per_iteration must be 1 for the unitized MVP.")
    if not (0 < config.risk.max_single_trade_risk_pct <= 0.02):
        raise ConfigError("max_single_trade_risk_pct must be in (0, 0.02].")
    if config.filters.min_credit_to_max_loss_ratio <= 0:
        raise ConfigError("min_credit_to_max_loss_ratio must be positive.")
    if config.filters.trend_ma_lookback_days < 50:
        raise ConfigError("trend_ma_lookback_days must be at least 50 to compute MA50.")
    if config.filters.iv_rank_lookback_days < 2:
        raise ConfigError("iv_rank_lookback_days must be at least 2.")
    if config.risk.same_direction_risk_pct <= 0:
        raise ConfigError("same_direction_risk_pct must be positive.")
    if config.risk.max_consecutive_losses < 1:
        raise ConfigError("max_consecutive_losses must be at least 1.")


def _load_dataclass(cls: type[T], raw: dict[str, Any]) -> T:
    allowed = {field.name for field in fields(cls)}
    values = {key: value for key, value in raw.items() if key in allowed}
    if cls is StrategyConfig and "underlyings" in values:
        values["underlyings"] = tuple(str(item).upper() for item in values["underlyings"])
    if cls is StrategyConfig and "structures" in values:
        values["structures"] = tuple(str(item).upper() for item in values["structures"])
    return cls(**values)  # type: ignore[arg-type]


def _load_event_config(raw: dict[str, Any]) -> EventConfig:
    blackout_dates = tuple(date.fromisoformat(item) for item in raw.get("blackout_dates", []))
    event_datetimes = tuple(
        _parse_datetime(item) for item in raw.get("event_datetimes", [])
    )
    return EventConfig(blackout_dates=blackout_dates, event_datetimes=event_datetimes)


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ConfigError(f"event_datetimes entries must include timezone offsets: {value}")
    return parsed


def _resolve_data_path(base_dir: Path, value: str) -> str:
    path = Path(value)
    if path.is_absolute():
        return str(path)
    return str((base_dir / path).resolve())
