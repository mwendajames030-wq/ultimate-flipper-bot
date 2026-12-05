"""The Flipper entry signal: M15 RSI(7) mean reversion."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from config import Settings
from core.indicators import atr_series, last_valid, rsi_series
from core.models import Candle


@dataclass(frozen=True)
class Signal:
    direction: str | None
    rsi: float | None
    atr: float | None
    price: float | None
    reason: str
    candle_count: int

    def to_dict(self) -> dict:
        return {
            "direction": self.direction,
            "rsi": round(self.rsi, 2) if self.rsi is not None else None,
            "atr": round(self.atr, 5) if self.atr is not None else None,
            "price": round(self.price, 5) if self.price is not None else None,
            "reason": self.reason,
            "candle_count": self.candle_count,
        }


class FlipperStrategy:
    def __init__(self, settings: Settings):
        self.settings = settings

    def evaluate(self, candles: Sequence[Candle]) -> Signal:
        # MT5 returns the still-forming bar as the last element.  Trading the
        # previous closed bar keeps the signal stable across a 15-minute cron.
        series = candles
        if self.settings.use_closed_candles and len(candles) > 1:
            series = candles[:-1]

        if len(series) <= self.settings.rsi_period:
            return Signal(
                direction=None,
                rsi=None,
                atr=None,
                price=series[-1].close if series else None,
                reason="not enough candles",
                candle_count=len(series),
            )

        closes = [c.close for c in series]
        rsi = last_valid(rsi_series(closes, self.settings.rsi_period))
        atr = last_valid(atr_series(series, self.settings.atr_period))
        price = closes[-1]

        if rsi is None or atr is None:
            return Signal(
                direction=None,
                rsi=rsi,
                atr=atr,
                price=price,
                reason="indicator warm-up incomplete",
                candle_count=len(series),
            )

        if self.settings.entry_mode == "always":
            direction = "BUY" if rsi <= 50.0 else "SELL"
            reason = f"always-in mode: RSI {rsi:.2f} -> {direction}"
        elif rsi < self.settings.rsi_oversold:
            direction = "BUY"
            reason = f"RSI {rsi:.2f} below {self.settings.rsi_oversold:.0f}"
        elif rsi > self.settings.rsi_overbought:
            direction = "SELL"
            reason = f"RSI {rsi:.2f} above {self.settings.rsi_overbought:.0f}"
        else:
            direction = None
            reason = f"RSI {rsi:.2f} inside neutral band"

        return Signal(
            direction=direction,
            rsi=rsi,
            atr=atr,
            price=price,
            reason=reason,
            candle_count=len(series),
        )
