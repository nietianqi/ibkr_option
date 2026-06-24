class BotError(Exception):
    """Base exception for expected bot failures."""


class ConfigError(BotError):
    """Raised when configuration is invalid or unsafe."""


class BrokerError(BotError):
    """Raised when IBKR communication fails."""


class LiveTradingDisabledError(BotError):
    """Raised when a live trading path is requested."""

