"""Runtime configuration for the Ultimate Flipper bot.

Every value is sourced from the environment so the same code can run on a
Windows GitHub Actions runner, a local workstation, or the simulator without
edits.  Secrets are never given a ``repr``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Iterable

from dotenv import load_dotenv

load_dotenv()

VALID_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return default if value is None else value.strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return default if raw == "" else int(raw)


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    return default if raw == "" else float(raw)


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw == "":
        return default
    return raw.lower() in {"1", "true", "yes", "y", "on"}


def _env_symbols(name: str, default: str) -> tuple[str, ...]:
    raw = _env(name, default)
    symbols = tuple(s.strip().upper() for s in raw.split(",") if s.strip())
    return symbols or (default,)


def _env_timeframes(name: str, default: str) -> tuple[str, ...]:
    raw = _env(name, default)
    frames = tuple(tf.strip().upper() for tf in raw.split(",") if tf.strip())
    return frames or (default.upper(),)


# Evidence-based starting points: faster RSI where the chart moves fast, the
# classic 14 on the higher frames.  Every value can be overridden from the
# workflow environment without touching this file.
DEFAULT_RSI_PROFILE = (
    "M1:7:20:80,"
    "M5:9:25:75,"
    "M15:9:30:70,"
    "M30:14:30:70,"
    "H1:14:30:70,"
    "H4:14:30:70"
)


def _parse_rsi_profile(raw: str) -> dict[str, tuple[int, float, float]]:
    """Parse ``TF:PERIOD:OVERSOLD:OVERBOUGHT`` entries into a lookup."""

    profile: dict[str, tuple[int, float, float]] = {}
    cleaned = (raw or "").strip()
    if not cleaned:
        return profile
    for chunk in cleaned.split(","):
        token = chunk.strip()
        if not token:
            continue
        parts = [part.strip() for part in token.split(":")]
        if len(parts) != 4:
            raise ValueError(
                "RSI_PROFILE entries must look like "
                f"TF:PERIOD:OVERSOLD:OVERBOUGHT, got {token!r}"
            )
        frame, period_raw, oversold_raw, overbought_raw = parts
        frame = frame.upper()
        if frame not in VALID_TIMEFRAMES:
            raise ValueError(
                f"RSI_PROFILE timeframe {frame!r} is not one of "
                f"{sorted(VALID_TIMEFRAMES)}"
            )
        try:
            period = int(period_raw)
            oversold = float(oversold_raw)
            overbought = float(overbought_raw)
        except ValueError as exc:
            raise ValueError(
                f"RSI_PROFILE entry {token!r} has a non-numeric value"
            ) from exc
        if period < 2:
            raise ValueError(
                f"RSI_PROFILE period for {frame} must be at least 2"
            )
        if not 0 < oversold < 50:
            raise ValueError(
                f"RSI_PROFILE oversold for {frame} must be between 0 and 50"
            )
        if not 50 < overbought < 100:
            raise ValueError(
                f"RSI_PROFILE overbought for {frame} must be between 50 and 100"
            )
        if oversold >= overbought:
            raise ValueError(
                f"RSI_PROFILE for {frame} needs oversold below overbought"
            )
        profile[frame] = (period, oversold, overbought)
    return profile


def _parse_rsi_symbol_levels(
    raw: str,
) -> dict[str, tuple[int | None, float, float]]:
    """Parse ``SYMBOL:OVERSOLD:OVERBOUGHT`` or ``SYMBOL:PERIOD:OVERSOLD:OVERBOUGHT``."""

    levels: dict[str, tuple[int | None, float, float]] = {}
    cleaned = (raw or "").strip()
    if not cleaned:
        return levels
    for chunk in cleaned.split(","):
        token = chunk.strip()
        if not token:
            continue
        parts = [part.strip() for part in token.split(":")]
        if len(parts) == 3:
            symbol, oversold_raw, overbought_raw = parts
            period: int | None = None
        elif len(parts) == 4:
            symbol, period_raw, oversold_raw, overbought_raw = parts
            try:
                period = int(period_raw)
            except ValueError as exc:
                raise ValueError(
                    f"RSI_SYMBOL_LEVELS period in {token!r} must be an integer"
                ) from exc
            if period < 2:
                raise ValueError(
                    f"RSI_SYMBOL_LEVELS period for {symbol.upper()} must be at least 2"
                )
        else:
            raise ValueError(
                "RSI_SYMBOL_LEVELS entries must look like "
                "SYMBOL:OVERSOLD:OVERBOUGHT or SYMBOL:PERIOD:OVERSOLD:OVERBOUGHT, "
                f"got {token!r}"
            )
        symbol = symbol.upper()
        if not symbol:
            raise ValueError("RSI_SYMBOL_LEVELS requires a non-empty symbol name")
        try:
            oversold = float(oversold_raw)
            overbought = float(overbought_raw)
        except ValueError as exc:
            raise ValueError(
                f"RSI_SYMBOL_LEVELS entry {token!r} has a non-numeric level"
            ) from exc
        if not 0 < oversold < 50:
            raise ValueError(
                f"RSI_SYMBOL_LEVELS oversold for {symbol} must be between 0 and 50"
            )
        if not 50 < overbought < 100:
            raise ValueError(
                f"RSI_SYMBOL_LEVELS overbought for {symbol} must be between 50 and 100"
            )
        if oversold >= overbought:
            raise ValueError(
                f"RSI_SYMBOL_LEVELS for {symbol} needs oversold below overbought"
            )
        levels[symbol] = (period, oversold, overbought)
    return levels


@dataclass(frozen=True)
class Settings:
    """Immutable bot settings.

    ``mt5_password`` is excluded from ``repr`` so a stray log line can never
    print the account password.
    """

    mt5_login: int | None = None
    mt5_password: str = field(default="", repr=False)
    mt5_server: str = ""
    mt5_path: str = ""
    mt5_portable: bool = False
    mt5_timeout_ms: int = 60_000
    mt5_connect_retries: int = 3

    # When set, talk to a MetaTrader 5 terminal through the mt5linux RPC
    # bridge instead of the native Windows MetaTrader5 package.
    mt5_rpc_host: str = ""
    mt5_rpc_port: int = 8001

    symbols: tuple[str, ...] = ("BITCOIN",)
    timeframe: str = "M15"
    timeframes: tuple[str, ...] = ()
    history_candles: int = 400

    rsi_period: int = 7
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    # Optional per-timeframe and per-symbol RSI overrides.  Blank means the
    # global RSI_PERIOD/RSI_OVERSOLD/RSI_OVERBOUGHT values above apply.
    rsi_profile: str = ""
    rsi_symbol_levels: str = ""
    entry_mode: str = "signal"
    atr_period: int = 14
    use_closed_candles: bool = True

    # Cleaner entries: confirm the RSI turn, require the higher-timeframe
    # trend to agree, and optionally restrict trading to UTC hours.
    confirm_reversal: bool = False
    trend_timeframe: str = ""
    trend_ema_period: int = 50
    trade_hours_utc: str = ""
    max_bursts_per_day: int = 0

    base_lot: float = 0.01
    martingale_mult: float = 1.6
    max_levels: int = 6
    grid_step_atr: float = 0.75
    grid_step_min_points: float = 0.0

    # Independent baskets.  The engine decides how many to open from account
    # equity, free margin, drawdown headroom, volatility and signal strength.
    max_baskets_per_symbol: int = 100
    signal_risk_percent: float = 10.0
    basket_risk_atr: float = 0.75
    basket_tp_ladder_atr: float = 0.0

    basket_tp_atr: float = 0.15
    basket_tp_min_points: float = 0.0
    basket_tp_spread_mult: float = 1.5
    tp_update_tolerance_points: float = 20.0

    max_daily_drawdown: float = 30.0
    max_total_volume: float = 0.50
    max_global_volume: float = 10.0
    max_spread_points: float = 0.0
    free_margin_buffer: float = 0.50
    breaker_close_scope: str = "bot"

    magic: int = 20_261_205
    deviation: int = 30
    dry_run: bool = True

    state_file: str = "state.json"
    log_file: str = "logs/flipper.log"
    log_level: str = "INFO"
    chart_candles: int = 120
    loop_interval: int = 60

    def active_timeframes(self) -> tuple[str, ...]:
        """Return the deduplicated scan universe in caller order."""

        raw = self.timeframes or (self.timeframe,)
        seen: set[str] = set()
        frames: list[str] = []
        for frame in raw:
            label = (frame or "").strip().upper()
            if label and label not in seen:
                seen.add(label)
                frames.append(label)
        return tuple(frames)

    def trend_timeframe_for(self, timeframe: str) -> str:
        """Pick the confirmation timeframe for one entry timeframe.

        ``TREND_TIMEFRAME=auto`` walks one meaningful step higher.  An explicit
        value overrides it for every timeframe; blank or ``off`` disables the
        filter.
        """

        configured = (self.trend_timeframe or "").strip().upper()
        if configured in {"", "OFF", "NONE"}:
            return ""
        if configured != "AUTO":
            return configured
        return {
            "M1": "M15",
            "M5": "M30",
            "M15": "H1",
            "M30": "H4",
            "H1": "D1",
            "H4": "D1",
            "D1": "W1",
            "W1": "",
        }.get((timeframe or "").strip().upper(), "")

    def rsi_profile_map(self) -> dict[str, tuple[int, float, float]]:
        """Return the parsed per-timeframe RSI presets."""

        return _parse_rsi_profile(self.rsi_profile)

    def rsi_symbol_level_map(
        self,
    ) -> dict[str, tuple[int | None, float, float]]:
        """Return the parsed per-symbol RSI overrides."""

        return _parse_rsi_symbol_levels(self.rsi_symbol_levels)

    def rsi_params_for(
        self, timeframe: str, symbol: str = ""
    ) -> tuple[int, float, float]:
        """Resolve ``(period, oversold, overbought)`` for one scan.

        Resolution order: global defaults, per-timeframe profile, then the
        symbol override.  A symbol entry may also pin its own period.
        """

        label = (timeframe or self.timeframe).strip().upper()
        period = self.rsi_period
        oversold = self.rsi_oversold
        overbought = self.rsi_overbought

        preset = self.rsi_profile_map().get(label)
        if preset is not None:
            period, oversold, overbought = preset

        override = self.rsi_symbol_level_map().get(
            (symbol or "").strip().upper()
        )
        if override is not None:
            override_period, override_oversold, override_overbought = override
            if override_period is not None:
                period = override_period
            oversold = override_oversold
            overbought = override_overbought

        return period, oversold, overbought

    @classmethod
    def from_env(cls) -> "Settings":
        login_raw = _env("MT5_LOGIN")
        frames = _env_timeframes(
            "TIMEFRAMES",
            _env("TIMEFRAME", "M15"),
        )
        chart_frame = _env("TIMEFRAME", frames[0]).upper()
        settings = cls(
            mt5_login=int(login_raw) if login_raw else None,
            mt5_password=_env("MT5_PASSWORD"),
            mt5_server=_env("MT5_SERVER"),
            mt5_path=_env("MT5_PATH"),
            mt5_portable=_env_bool("MT5_PORTABLE", False),
            mt5_timeout_ms=_env_int("MT5_TIMEOUT_MS", 60_000),
            mt5_connect_retries=_env_int("MT5_CONNECT_RETRIES", 3),
            mt5_rpc_host=_env("MT5_RPC_HOST"),
            mt5_rpc_port=_env_int("MT5_RPC_PORT", 8001),
            symbols=_env_symbols("SYMBOLS", "BITCOIN"),
            timeframe=chart_frame,
            timeframes=frames,
            history_candles=_env_int("HISTORY_CANDLES", 400),
            rsi_period=_env_int("RSI_PERIOD", 7),
            rsi_oversold=_env_float("RSI_OVERSOLD", 30.0),
            rsi_overbought=_env_float("RSI_OVERBOUGHT", 70.0),
            rsi_profile=_env("RSI_PROFILE", DEFAULT_RSI_PROFILE),
            rsi_symbol_levels=_env("RSI_SYMBOL_LEVELS", ""),
            entry_mode=_env("ENTRY_MODE", "signal").lower(),
            atr_period=_env_int("ATR_PERIOD", 14),
            use_closed_candles=_env_bool("SIGNAL_ON_CLOSED_CANDLES", True),
            confirm_reversal=_env_bool("CONFIRM_REVERSAL", False),
            trend_timeframe=_env("TREND_TIMEFRAME", "").upper(),
            trend_ema_period=_env_int("TREND_EMA_PERIOD", 50),
            trade_hours_utc=_env("TRADE_HOURS_UTC", ""),
            max_bursts_per_day=_env_int("MAX_BURSTS_PER_DAY", 0),
            base_lot=_env_float("BASE_LOT", 0.01),
            martingale_mult=_env_float("MARTINGALE_MULT", 1.6),
            max_levels=_env_int("MAX_LEVELS", 6),
            grid_step_atr=_env_float("GRID_STEP_ATR", 0.75),
            grid_step_min_points=_env_float("GRID_STEP_MIN_POINTS", 0.0),
            max_baskets_per_symbol=_env_int("MAX_BASKETS_PER_SYMBOL", 100),
            signal_risk_percent=_env_float("SIGNAL_RISK_PERCENT", 10.0),
            basket_risk_atr=_env_float("BASKET_RISK_ATR", 0.75),
            basket_tp_ladder_atr=_env_float("BASKET_TP_LADDER_ATR", 0.10),
            basket_tp_atr=_env_float("BASKET_TP_ATR", 0.15),
            basket_tp_min_points=_env_float("BASKET_TP_MIN_POINTS", 0.0),
            basket_tp_spread_mult=_env_float("BASKET_TP_SPREAD_MULT", 1.5),
            tp_update_tolerance_points=_env_float(
                "TP_UPDATE_TOLERANCE_POINTS", 20.0
            ),
            max_daily_drawdown=_env_float("MAX_DAILY_DRAWDOWN", 30.0),
            max_total_volume=_env_float("MAX_TOTAL_VOLUME", 0.50),
            max_global_volume=_env_float("MAX_GLOBAL_VOLUME", 10.0),
            max_spread_points=_env_float("MAX_SPREAD_POINTS", 0.0),
            free_margin_buffer=_env_float("FREE_MARGIN_BUFFER", 0.50),
            breaker_close_scope=_env("BREAKER_CLOSE_SCOPE", "bot").lower(),
            magic=_env_int("MAGIC", 20_261_205),
            deviation=_env_int("DEVIATION", 30),
            dry_run=_env_bool("DRY_RUN", True),
            state_file=_env("STATE_FILE", "state.json"),
            log_file=_env("LOG_FILE", "logs/flipper.log"),
            log_level=_env("LOG_LEVEL", "INFO").upper(),
            chart_candles=_env_int("CHART_CANDLES", 120),
            loop_interval=_env_int("LOOP_INTERVAL", 60),
        )
        return settings

    def with_overrides(self, **kwargs) -> "Settings":
        return replace(self, **kwargs)

    def validate(self, require_credentials: bool = True) -> None:
        errors: list[str] = []

        frames = self.active_timeframes()
        if not frames:
            errors.append("TIMEFRAMES must contain at least one timeframe")
        for frame in frames:
            if frame not in VALID_TIMEFRAMES:
                errors.append(
                    f"TIMEFRAMES must use {sorted(VALID_TIMEFRAMES)}, "
                    f"got {frame!r}"
                )
        if self.timeframe not in VALID_TIMEFRAMES:
            errors.append(
                f"TIMEFRAME must be one of {sorted(VALID_TIMEFRAMES)}, got {self.timeframe!r}"
            )
        if not self.symbols:
            errors.append("SYMBOLS must contain at least one symbol")
        if self.history_candles < 50:
            errors.append("HISTORY_CANDLES must be at least 50")
        if self.rsi_period < 2:
            errors.append("RSI_PERIOD must be at least 2")
        if not 0 < self.rsi_oversold < 50:
            errors.append("RSI_OVERSOLD must be between 0 and 50")
        if not 50 < self.rsi_overbought < 100:
            errors.append("RSI_OVERBOUGHT must be between 50 and 100")
        for parser in (self.rsi_profile_map, self.rsi_symbol_level_map):
            try:
                parser()
            except ValueError as exc:
                errors.append(str(exc))
        if self.entry_mode not in {"signal", "always"}:
            errors.append("ENTRY_MODE must be 'signal' or 'always'")
        if self.atr_period < 2:
            errors.append("ATR_PERIOD must be at least 2")
        trend_label = (self.trend_timeframe or "").strip().upper()
        if (
            trend_label
            and trend_label not in VALID_TIMEFRAMES
            and trend_label not in {"AUTO", "OFF", "NONE"}
        ):
            errors.append(
                f"TREND_TIMEFRAME must be blank, AUTO, OFF or one of "
                f"{sorted(VALID_TIMEFRAMES)}, got {self.trend_timeframe!r}"
            )
        if self.trend_ema_period < 2:
            errors.append("TREND_EMA_PERIOD must be at least 2")
        if self.max_bursts_per_day < 0:
            errors.append("MAX_BURSTS_PER_DAY cannot be negative")
        if self.trade_hours_utc:
            parts = self.trade_hours_utc.split("-")
            valid_hours = False
            if len(parts) == 2:
                try:
                    start_hour, end_hour = (int(part) for part in parts)
                    valid_hours = (
                        0 <= start_hour <= 23 and 0 <= end_hour <= 24
                    )
                except ValueError:
                    valid_hours = False
            if not valid_hours:
                errors.append(
                    "TRADE_HOURS_UTC must be blank or HH-HH in UTC, "
                    "for example 7-21"
                )
        if self.base_lot <= 0:
            errors.append("BASE_LOT must be positive")
        if self.martingale_mult < 1:
            errors.append("MARTINGALE_MULT must be at least 1")
        if self.max_levels < 1:
            errors.append("MAX_LEVELS must be at least 1")
        if not 1 <= self.max_baskets_per_symbol <= 999:
            errors.append("MAX_BASKETS_PER_SYMBOL must be between 1 and 999")
        if not 0 < self.signal_risk_percent <= 100:
            errors.append("SIGNAL_RISK_PERCENT must be in (0, 100]")
        if self.basket_risk_atr <= 0:
            errors.append("BASKET_RISK_ATR must be positive")
        if self.basket_tp_ladder_atr < 0:
            errors.append("BASKET_TP_LADDER_ATR cannot be negative")
        if self.grid_step_atr <= 0 and self.grid_step_min_points <= 0:
            errors.append("Set GRID_STEP_ATR or GRID_STEP_MIN_POINTS above zero")
        if self.basket_tp_atr <= 0 and self.basket_tp_min_points <= 0:
            errors.append("Set BASKET_TP_ATR or BASKET_TP_MIN_POINTS above zero")
        if not 0 < self.max_daily_drawdown <= 100:
            errors.append("MAX_DAILY_DRAWDOWN must be in (0, 100]")
        if self.max_total_volume <= 0:
            errors.append("MAX_TOTAL_VOLUME must be positive")
        if self.max_total_volume < self.base_lot:
            errors.append("MAX_TOTAL_VOLUME must be at least BASE_LOT")
        if self.max_global_volume <= 0:
            errors.append("MAX_GLOBAL_VOLUME must be positive")
        if self.max_global_volume < self.base_lot:
            errors.append("MAX_GLOBAL_VOLUME must be at least BASE_LOT")
        if self.breaker_close_scope not in {"all", "bot"}:
            errors.append("BREAKER_CLOSE_SCOPE must be 'all' or 'bot'")
        if self.free_margin_buffer < 0:
            errors.append("FREE_MARGIN_BUFFER cannot be negative")
        if self.chart_candles < 10:
            errors.append("CHART_CANDLES must be at least 10")

        if require_credentials:
            if not self.mt5_login:
                errors.append("MT5_LOGIN is required")
            elif self.mt5_login <= 0:
                errors.append("MT5_LOGIN must be a positive integer")
            if not self.mt5_password:
                errors.append("MT5_PASSWORD is required")
            if not self.mt5_server:
                errors.append("MT5_SERVER is required")

        if errors:
            raise ValueError("Invalid configuration: " + "; ".join(errors))

    def public_snapshot(self) -> dict:
        """A credential-free view safe to write into state.json."""

        return {
            "symbols": list(self.symbols),
            "timeframe": self.timeframe,
            "timeframes": list(self.active_timeframes()),
            "rsi_period": self.rsi_period,
            "rsi_oversold": self.rsi_oversold,
            "rsi_overbought": self.rsi_overbought,
            "rsi_profile": self.rsi_profile,
            "rsi_symbol_levels": self.rsi_symbol_levels,
            "entry_mode": self.entry_mode,
            "atr_period": self.atr_period,
            "use_closed_candles": self.use_closed_candles,
            "confirm_reversal": self.confirm_reversal,
            "trend_timeframe": self.trend_timeframe,
            "trend_ema_period": self.trend_ema_period,
            "trade_hours_utc": self.trade_hours_utc,
            "max_bursts_per_day": self.max_bursts_per_day,
            "base_lot": self.base_lot,
            "martingale_mult": self.martingale_mult,
            "max_levels": self.max_levels,
            "grid_step_atr": self.grid_step_atr,
            "grid_step_min_points": self.grid_step_min_points,
            "max_baskets_per_symbol": self.max_baskets_per_symbol,
            "signal_risk_percent": self.signal_risk_percent,
            "basket_risk_atr": self.basket_risk_atr,
            "basket_tp_ladder_atr": self.basket_tp_ladder_atr,
            "basket_tp_atr": self.basket_tp_atr,
            "basket_tp_min_points": self.basket_tp_min_points,
            "max_daily_drawdown": self.max_daily_drawdown,
            "max_total_volume": self.max_total_volume,
            "max_global_volume": self.max_global_volume,
            "max_spread_points": self.max_spread_points,
            "breaker_close_scope": self.breaker_close_scope,
            "magic": self.magic,
            "deviation": self.deviation,
            "dry_run": self.dry_run,
        }


def parse_symbols(raw: str | Iterable[str]) -> tuple[str, ...]:
    if isinstance(raw, str):
        values = raw.split(",")
    else:
        values = list(raw)
    cleaned = tuple(str(v).strip().upper() for v in values if str(v).strip())
    return cleaned
