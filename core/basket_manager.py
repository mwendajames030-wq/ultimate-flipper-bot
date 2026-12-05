"""Martingale basket construction, grid triggers and basket-level take profit."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

from config import Settings
from core.models import Position, SymbolInfo, Tick


@dataclass(frozen=True)
class Basket:
    symbol: str
    direction: str
    positions: tuple[Position, ...]
    volume: float
    avg_entry: float
    last_entry: float
    tp: float | None
    profit: float
    opened_at: int

    @property
    def levels(self) -> int:
        return len(self.positions)

    @property
    def tickets(self) -> tuple[int, ...]:
        return tuple(p.ticket for p in self.positions)

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "direction": self.direction,
            "levels": self.levels,
            "volume": round(self.volume, 4),
            "avg_entry": round(self.avg_entry, 5),
            "last_entry": round(self.last_entry, 5),
            "tp": round(self.tp, 5) if self.tp else None,
            "profit": round(self.profit, 2),
            "opened_at": self.opened_at,
            "positions": [p.to_dict() for p in self.positions],
        }


class BasketManager:
    def __init__(self, settings: Settings):
        self.settings = settings

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def build_baskets(self, positions: Iterable[Position]) -> list[Basket]:
        groups: dict[tuple[str, str], list[Position]] = {}
        for position in positions:
            if position.volume <= 0:
                continue
            key = (position.symbol.upper(), position.side)
            groups.setdefault(key, []).append(position)

        baskets: list[Basket] = []
        for (symbol, direction), group in groups.items():
            ordered = sorted(group, key=lambda p: (p.time, p.ticket))
            total_volume = sum(p.volume for p in ordered)
            if total_volume <= 0:
                continue
            weighted = sum(p.price_open * p.volume for p in ordered)
            avg_entry = weighted / total_volume
            last = ordered[-1]
            tp_values = {round(p.tp, 5) for p in ordered if p.tp > 0}
            tp = next(iter(tp_values)) if len(tp_values) == 1 else None
            baskets.append(
                Basket(
                    symbol=symbol,
                    direction=direction,
                    positions=tuple(ordered),
                    volume=total_volume,
                    avg_entry=avg_entry,
                    last_entry=last.price_open,
                    tp=tp,
                    profit=sum(p.profit + p.swap for p in ordered),
                    opened_at=ordered[0].time,
                )
            )
        return baskets

    def basket_for(self, baskets: Sequence[Basket], symbol: str) -> Basket | None:
        symbol = symbol.upper()
        matches = [b for b in baskets if b.symbol.upper() == symbol]
        if not matches:
            return None
        # One direction per symbol is the expected state.  If a manual trade
        # created the opposite direction, manage the older basket first.
        return sorted(matches, key=lambda b: b.opened_at)[0]

    # ------------------------------------------------------------------
    # Grid and sizing
    # ------------------------------------------------------------------
    def grid_step(self, atr: float | None, symbol: SymbolInfo) -> float:
        atr_step = max(0.0, (atr or 0.0) * self.settings.grid_step_atr)
        fixed_step = max(0.0, self.settings.grid_step_min_points * symbol.point)
        step = max(atr_step, fixed_step)
        return step if step > 0 else symbol.point * 10.0

    def should_add(
        self,
        basket: Basket,
        entry_price: float,
        atr: float | None,
        symbol: SymbolInfo,
    ) -> bool:
        step = self.grid_step(atr, symbol)
        if basket.direction == "BUY":
            return entry_price <= basket.last_entry - step
        return entry_price >= basket.last_entry + step

    def next_volume(self, basket: Basket, symbol: SymbolInfo) -> float:
        # 1.6x the most recent level.  Rounding *up* matters: with a 0.01 lot
        # step, flooring 1.6 x 0.01 would silently keep the same size and
        # break the martingale progression.
        last_volume = (
            basket.positions[-1].volume
            if basket.positions
            else self.settings.base_lot
        )
        raw = last_volume * self.settings.martingale_mult
        return self.round_volume(raw, symbol, round_up=True)

    def round_volume(
        self, volume: float, symbol: SymbolInfo, round_up: bool = False
    ) -> float:
        step = symbol.volume_step or 0.01
        minimum = symbol.volume_min or step
        maximum = (
            symbol.volume_max
            if symbol.volume_max and symbol.volume_max > 0
            else float("inf")
        )
        if round_up:
            steps = math.ceil((volume / step) - 1e-9)
        else:
            steps = math.floor((volume / step) + 1e-9)
        rounded = steps * step
        rounded = max(rounded, minimum)
        rounded = min(rounded, maximum)
        return round(rounded, 8)

    def total_volume_with_next(
        self, basket: Basket, symbol: SymbolInfo
    ) -> tuple[float, float]:
        next_lot = self.next_volume(basket, symbol)
        return basket.volume + next_lot, next_lot

    # ------------------------------------------------------------------
    # Basket take profit
    # ------------------------------------------------------------------
    def tp_buffer(self, atr: float | None, symbol: SymbolInfo, tick: Tick) -> float:
        atr_buffer = max(0.0, (atr or 0.0) * self.settings.basket_tp_atr)
        fixed_buffer = max(
            0.0, self.settings.basket_tp_min_points * symbol.point
        )
        spread_buffer = max(
            0.0, tick.spread * self.settings.basket_tp_spread_mult
        )
        # FxPro and other crypto CFDs enforce a minimum distance between the
        # market price and any SL/TP.  Ignoring trade_stops_level produces
        # retcode 10016 "Invalid stops" even when the TP is on the right side.
        stops_points = max(0, symbol.trade_stops_level) + max(
            0, symbol.trade_freeze_level
        )
        # Keep a 10% cushion so normal tick movement between signal and order
        # does not turn an exactly-at-the-limit TP into 10016 again.
        stops_buffer = stops_points * symbol.point * 1.10
        buffer = max(atr_buffer, fixed_buffer, spread_buffer, stops_buffer)
        if buffer <= 0:
            buffer = symbol.point * 10.0
        return buffer

    def compute_tp(
        self,
        direction: str,
        reference_price: float,
        atr: float | None,
        symbol: SymbolInfo,
        tick: Tick,
    ) -> float:
        buffer = self.tp_buffer(atr, symbol, tick)
        if direction == "BUY":
            target = reference_price + buffer
        else:
            target = reference_price - buffer
        return round(target, symbol.digits)

    def basket_tp(
        self,
        basket: Basket,
        atr: float | None,
        symbol: SymbolInfo,
        tick: Tick,
    ) -> float:
        return self.compute_tp(
            basket.direction, basket.avg_entry, atr, symbol, tick
        )

    def needs_tp_update(
        self, position: Position, target_tp: float, symbol: SymbolInfo
    ) -> bool:
        if position.tp <= 0:
            return True
        tolerance = self.settings.tp_update_tolerance_points * symbol.point
        return abs(position.tp - target_tp) > tolerance

    # ------------------------------------------------------------------
    # Risk helpers
    # ------------------------------------------------------------------
    def required_margin(
        self, volume: float, price: float, symbol: SymbolInfo, leverage: int
    ) -> float:
        if symbol.margin_initial > 0:
            return volume * symbol.margin_initial
        if leverage <= 0:
            leverage = 100
        contract = symbol.contract_size or 1.0
        return (volume * contract * price) / leverage

    def can_add_level(
        self,
        basket: Basket,
        symbol: SymbolInfo,
        tick: Tick,
        free_margin: float,
        leverage: int,
    ) -> tuple[bool, str, float]:
        if basket.levels >= self.settings.max_levels:
            return False, f"max levels reached ({self.settings.max_levels})", 0.0

        total_volume, next_lot = self.total_volume_with_next(basket, symbol)
        if total_volume > self.settings.max_total_volume + 1e-9:
            return (
                False,
                f"max total volume {self.settings.max_total_volume} would be exceeded",
                0.0,
            )

        entry_price = tick.ask if basket.direction == "BUY" else tick.bid
        margin = self.required_margin(next_lot, entry_price, symbol, leverage)
        needed = margin * (1.0 + self.settings.free_margin_buffer)
        if free_margin < needed:
            return (
                False,
                f"free margin {free_margin:.2f} below required {needed:.2f}",
                0.0,
            )
        return True, "ok", next_lot
