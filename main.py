"""Ultimate Flipper bot entry point.

``python main.py --once`` is the GitHub Actions path: connect, scan, trade,
write ``state.json`` and exit.  ``--simulate`` exercises the full loop on a
deterministic synthetic market without Windows or MT5.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone
from typing import Any, Sequence

from config import Settings, parse_symbols
from core.basket_manager import Basket, BasketManager
from core.models import Account, OrderResult, SymbolInfo, Tick
from core.mt5_client import MT5Client, MT5Error
from core.risk_manager import DailyState, RiskManager
from core.simulator import SimulatedMT5Client
from core.state_store import StateStore, utc_now_iso
from strategy.engine import FlipperStrategy

TIMEFRAME_MINUTES = {
    "M1": 1,
    "M5": 5,
    "M15": 15,
    "M30": 30,
    "H1": 60,
    "H4": 240,
    "D1": 1440,
    "W1": 10080,
}


def build_logger(settings: Settings) -> logging.Logger:
    logger = logging.getLogger("flipper")
    logger.setLevel(getattr(logging, settings.log_level, logging.INFO))
    logger.propagate = False
    logger.handlers.clear()

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    logger.addHandler(stream)

    if settings.log_file:
        directory = os.path.dirname(os.path.abspath(settings.log_file))
        os.makedirs(directory, exist_ok=True)
        file_handler = RotatingFileHandler(
            settings.log_file,
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    logging.getLogger("flipper.mt5").setLevel(logger.level)
    logging.getLogger("flipper.sim").setLevel(logger.level)
    return logger


def redact(text: str, secrets: Sequence[str]) -> str:
    cleaned = str(text)
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(str(secret), "***")
    return cleaned


def record(actions: list[dict], action: str, **fields: Any) -> dict:
    entry = {"time": utc_now_iso(), "action": action}
    entry.update(fields)
    actions.append(entry)
    return entry


def save_check_state(
    store: StateStore,
    settings: Settings,
    report: dict | None,
    error: str | None,
    started: float,
    started_at: str,
) -> dict:
    """Persist a login/connection check without touching baskets or daily risk."""

    state = store.load()
    finished_at = utc_now_iso()
    ok = error is None
    report = report or {}
    account = report.get("account") or {}
    symbol_errors = report.get("errors") or []
    if account:
        state["account"] = account

    state["check"] = {
        "status": "ok" if ok and not symbol_errors else ("warning" if ok else "error"),
        "error": error,
        "errors": symbol_errors,
        "checked_at": finished_at,
        "account": account,
        "terminal": report.get("terminal") or {},
        "symbols": report.get("symbols") or {},
        "dry_run": settings.dry_run,
    }
    state["last_run"] = {
        "status": "ok" if ok and not symbol_errors else ("warning" if ok else "error"),
        "kind": "check",
        "error": error,
        "errors": symbol_errors,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "actions": 0,
    }
    state.setdefault("actions", [])
    state["actions"] = (state.get("actions") or [])[-99:] + [
        {
            "time": finished_at,
            "action": "check",
            "ok": ok,
            "error": error,
        }
    ]
    if state.get("mode") in (None, "", "unknown"):
        state["mode"] = "check"
    if ok:
        store.append_history(state)
    store.save(state)
    return state


class FlipperBot:
    def __init__(
        self,
        settings: Settings,
        client: Any,
        store: StateStore,
        logger: logging.Logger,
        mode: str = "live",
    ):
        self.settings = settings
        self.client = client
        self.store = store
        self.logger = logger
        self.mode = mode
        self.strategy = FlipperStrategy(settings)
        self.baskets = BasketManager(settings)
        self.risk = RiskManager(settings)
        self.bot_magics = self.baskets.bot_magics()

    # ------------------------------------------------------------------
    # Public entry points
    # ------------------------------------------------------------------
    def run_once(self) -> dict:
        started = time.monotonic()
        started_at = utc_now_iso()
        actions: list[dict] = []
        state = self.store.load()
        state["mode"] = self.mode

        try:
            self.client.connect(require_trading=not self.settings.dry_run)
            account = self.client.get_account()
            daily = DailyState.from_dict(state.get("daily"), account.equity)
            daily = self.risk.roll(daily, account.equity)
            daily = self.risk.update(daily, account.equity)

            if daily.halted:
                record(
                    actions,
                    "halted",
                    reason=daily.halt_reason,
                    date=daily.date,
                )
                self._flatten_if_needed(actions)
                return self._finish(
                    state,
                    account,
                    daily,
                    actions,
                    started,
                    started_at,
                    status="halted",
                )

            if self.risk.breached(daily, account.equity):
                daily = self.risk.halt(
                    daily,
                    f"Daily drawdown {daily.drawdown_pct:.2f}% reached "
                    f"{self.settings.max_daily_drawdown:.2f}%",
                )
                record(
                    actions,
                    "circuit_breaker",
                    drawdown_pct=round(daily.drawdown_pct, 2),
                    limit=self.settings.max_daily_drawdown,
                )
                self._flatten_if_needed(actions)
                account = self.client.get_account()
                return self._finish(
                    state,
                    account,
                    daily,
                    actions,
                    started,
                    started_at,
                    status="halted",
                )

            positions = self.client.get_positions()
            bot_positions = [
                p for p in positions if p.magic in self.bot_magics
            ]
            baskets = self.baskets.build_baskets(bot_positions)

            symbols_state: dict[str, dict] = {}
            symbol_errors: list[str] = []
            for symbol in self.settings.symbols:
                try:
                    symbols_state[symbol] = self._process_symbol(
                        symbol, account, daily, baskets, actions
                    )
                except Exception as exc:
                    message = redact(
                        str(exc), [self.settings.mt5_password]
                    )
                    self.logger.exception("Symbol %s failed: %s", symbol, message)
                    symbols_state[symbol] = {
                        "error": message,
                        "chart": [],
                        "signal": {},
                    }
                    symbol_errors.append(f"{symbol}: {message}")
                    record(actions, "symbol_error", symbol=symbol, error=message)

            account = self.client.get_account()
            daily = self.risk.update(daily, account.equity)
            if self.risk.breached(daily, account.equity):
                daily = self.risk.halt(
                    daily,
                    f"Daily drawdown {daily.drawdown_pct:.2f}% reached "
                    f"{self.settings.max_daily_drawdown:.2f}%",
                )
                record(
                    actions,
                    "circuit_breaker",
                    drawdown_pct=round(daily.drawdown_pct, 2),
                    limit=self.settings.max_daily_drawdown,
                )
                self._flatten_if_needed(actions)
                account = self.client.get_account()

            state["symbols"] = symbols_state
            status = "partial" if symbol_errors else "ok"
            return self._finish(
                state,
                account,
                daily,
                actions,
                started,
                started_at,
                status=status,
                errors=symbol_errors or None,
            )
        except Exception as exc:
            message = redact(str(exc), [self.settings.mt5_password])
            self.logger.exception("Run failed: %s", message)
            state["mode"] = self.mode
            state["last_run"] = {
                "status": "error",
                "error": message,
                "started_at": started_at,
                "finished_at": utc_now_iso(),
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
            state.setdefault("actions", [])
            state["actions"] = (state.get("actions") or [])[-99:] + [
                {
                    "time": utc_now_iso(),
                    "action": "error",
                    "error": message,
                }
            ]
            self.store.save(state)
            raise
        finally:
            try:
                self.client.shutdown()
            except Exception:
                pass

    def run_check(self) -> dict:
        self.client.connect(require_trading=False)
        try:
            account = self.client.get_account()
            terminal = self.client.check_trading_ready()
            symbols: dict[str, dict] = {}
            errors: list[dict] = []
            for symbol in self.settings.symbols:
                try:
                    self.client.ensure_symbol(symbol)
                    signals, candles_by_tf, chart_tf, chosen = (
                        self._scan_timeframes(symbol)
                    )
                    signal = chosen or signals[chart_tf]
                    candles = candles_by_tf[chart_tf]
                    tick = self.client.get_tick(symbol)
                    info = self.client.get_symbol_info(symbol)
                    positions = self.client.get_positions(symbol=symbol)
                    positions = [
                        p for p in positions if p.magic in self.bot_magics
                    ]
                    baskets = self.baskets.build_baskets(positions)
                    basket = self.baskets.basket_for(baskets, symbol)
                    target_tp = None
                    if basket:
                        basket_frame = (
                            basket.timeframe or self.settings.timeframe
                        )
                        basket_signal = (
                            signals.get(basket_frame) or signal
                        )
                        target_tp = self.baskets.basket_tp(
                            basket, basket_signal.atr, info, tick
                        )
                    symbols[symbol] = {
                        "signal": signal.to_dict(),
                        "timeframes": {
                            frame: candidate.to_dict()
                            for frame, candidate in signals.items()
                        },
                        "chart_timeframe": chart_tf,
                        "tick": {
                            "bid": tick.bid,
                            "ask": tick.ask,
                            "spread": round(tick.spread, info.digits),
                            "spread_points": round(tick.spread / info.point, 1),
                        },
                        "symbol": info.to_dict(),
                        "candles": len(candles),
                        "basket": basket.to_dict() if basket else None,
                        "baskets": [b.to_dict() for b in baskets],
                        "basket_tp": target_tp,
                    }
                except Exception as exc:
                    # A missing or not-yet-synchronised symbol must not hide
                    # a successful login and account read.
                    errors.append({"symbol": symbol, "error": str(exc)})
                    symbols[symbol] = {"error": str(exc)}
            return {
                "account": account.to_dict(),
                "terminal": terminal,
                "symbols": symbols,
                "errors": errors,
                "dry_run": self.settings.dry_run,
                "mode": self.mode,
            }
        finally:
            self.client.shutdown()

    # ------------------------------------------------------------------
    # Symbol processing
    # ------------------------------------------------------------------
    def _process_symbol(
        self,
        symbol: str,
        account: Account,
        daily: DailyState,
        baskets: list[Basket],
        actions: list[dict],
    ) -> dict:
        signals, candles_by_tf, chart_tf, chosen = self._scan_timeframes(
            symbol
        )
        signal = chosen or signals[chart_tf]
        candles = candles_by_tf[chart_tf]
        tick = self.client.get_tick(symbol)
        info = self.client.get_symbol_info(symbol)
        symbol_baskets = self.baskets.baskets_for_symbol(baskets, symbol)
        global_volume = self.baskets.global_volume(baskets)
        free_margin = account.margin_free

        symbol_state: dict[str, Any] = {
            "price": round(tick.mid, info.digits),
            "bid": round(tick.bid, info.digits),
            "ask": round(tick.ask, info.digits),
            "spread": round(tick.spread, info.digits),
            "spread_points": round(tick.spread / info.point, 1),
            "rsi": round(signal.rsi, 2) if signal.rsi is not None else None,
            "atr": round(signal.atr, 5) if signal.atr is not None else None,
            "signal": signal.to_dict(),
            "timeframes": {
                frame: candidate.to_dict()
                for frame, candidate in signals.items()
            },
            "chart_timeframe": chart_tf,
            "basket": None,
            "baskets": [],
            "chart": [
                candle.to_dict()
                for candle in candles[-self.settings.chart_candles :]
            ],
        }

        if symbol_baskets:
            for basket in symbol_baskets:
                basket_frame = basket.timeframe or self.settings.timeframe
                basket_signal = signals.get(basket_frame) or signal
                basket_atr = basket_signal.atr
                target_tp = self._update_basket_tp(
                    symbol, basket, basket_atr, info, tick, actions
                )
                entry_price = (
                    tick.ask if basket.direction == "BUY" else tick.bid
                )
                if self.baskets.should_add(
                    basket, entry_price, basket_atr, info
                ):
                    can_add, reason, next_lot = self.baskets.can_add_level(
                        basket,
                        info,
                        tick,
                        free_margin,
                        account.leverage,
                        global_volume=global_volume,
                    )
                    if can_add:
                        result = self._place(
                            symbol,
                            basket.direction,
                            next_lot,
                            target_tp,
                            comment=(
                                f"{basket.timeframe or self.settings.timeframe} "
                                f"{basket.name}-L{basket.levels + 1}"
                            ),
                            actions=actions,
                            magic=basket.magic,
                            slot=basket.slot,
                        )
                        if result is None or result.ok:
                            global_volume += next_lot
                            margin = self.baskets.required_margin(
                                next_lot,
                                entry_price,
                                info,
                                account.leverage,
                            )
                            free_margin -= margin * (
                                1.0 + self.settings.free_margin_buffer
                            )
                            self._rebalance_after_fill(
                                symbol, signals, basket_atr, actions
                            )
                    else:
                        record(
                            actions,
                            "grid_skip",
                            symbol=symbol,
                            basket=basket.name,
                            slot=basket.slot,
                            timeframe=basket.timeframe,
                            reason=reason,
                            levels=basket.levels,
                        )
                else:
                    record(
                        actions,
                        "hold",
                        symbol=symbol,
                        basket=basket.name,
                        slot=basket.slot,
                        timeframe=basket.timeframe,
                        direction=basket.direction,
                        levels=basket.levels,
                        tp=round(target_tp, info.digits),
                    )
        elif signal.direction:
            entry_price = (
                tick.ask if signal.direction == "BUY" else tick.bid
            )
            if not self._session_ok():
                record(
                    actions,
                    "entry_skip",
                    symbol=symbol,
                    timeframe=signal.timeframe,
                    reason="outside TRADE_HOURS_UTC",
                    hour_utc=datetime.now(timezone.utc).hour,
                )
            elif not self._spread_ok(tick, info):
                record(
                    actions,
                    "entry_skip",
                    symbol=symbol,
                    timeframe=signal.timeframe,
                    reason="spread filter",
                    spread_points=round(tick.spread / info.point, 1),
                )
            else:
                self._open_basket_burst(
                    symbol,
                    signal.direction,
                    signal,
                    tick,
                    info,
                    account,
                    daily,
                    baskets,
                    actions,
                )
        else:
            record(
                actions,
                "scan",
                symbol=symbol,
                timeframe=signal.timeframe,
                rsi=round(signal.rsi, 2) if signal.rsi is not None else None,
                reason=signal.reason,
                timeframes={
                    frame: candidate.direction
                    for frame, candidate in signals.items()
                },
            )

        refreshed_positions = self.client.get_positions(symbol=symbol)
        refreshed_positions = [
            p for p in refreshed_positions if p.magic in self.bot_magics
        ]
        refreshed_baskets = self.baskets.build_baskets(refreshed_positions)
        refreshed = self.baskets.baskets_for_symbol(
            refreshed_baskets, symbol
        )
        symbol_state["baskets"] = [b.to_dict() for b in refreshed]
        if refreshed:
            symbol_state["basket"] = refreshed[0].to_dict()
        return symbol_state

    def _open_basket_burst(
        self,
        symbol: str,
        direction: str,
        signal: Any,
        tick: Tick,
        info: SymbolInfo,
        account: Account,
        daily: DailyState,
        baskets: list[Basket],
        actions: list[dict],
    ) -> None:
        """Open an account-sized burst of independent baskets."""

        volume = self.baskets.round_volume(self.settings.base_lot, info)
        if volume > self.settings.max_total_volume + 1e-9:
            record(
                actions,
                "entry_skip",
                symbol=symbol,
                reason="base lot exceeds MAX_TOTAL_VOLUME",
            )
            return

        if (
            self.settings.max_bursts_per_day > 0
            and daily.bursts >= self.settings.max_bursts_per_day
        ):
            record(
                actions,
                "entry_skip",
                symbol=symbol,
                reason="daily burst cap reached",
                bursts=daily.bursts,
                limit=self.settings.max_bursts_per_day,
            )
            return

        max_slots = max(1, self.settings.max_baskets_per_symbol)
        global_volume = self.baskets.global_volume(baskets)
        free_margin = account.margin_free
        entry_price = tick.ask if direction == "BUY" else tick.bid
        if self.settings.entry_mode == "always":
            threshold = 50.0
        elif direction == "BUY":
            threshold = self.settings.rsi_oversold
        else:
            threshold = self.settings.rsi_overbought
        rsi = signal.rsi
        if rsi is None:
            strength = 0.75
        else:
            distance = abs(float(rsi) - threshold)
            strength = min(1.0, 0.5 + distance / 40.0)

        wanted, sizing = self.baskets.adaptive_basket_count(
            equity=account.equity,
            free_margin=free_margin,
            leverage=account.leverage,
            direction=direction,
            atr=signal.atr,
            symbol=info,
            tick=tick,
            global_volume=global_volume,
            drawdown_pct=daily.drawdown_pct,
            signal_strength=strength,
        )
        if wanted > 1 and not account.hedging:
            record(
                actions,
                "entry_skip",
                symbol=symbol,
                reason=(
                    f"{account.margin_mode_name} account merges same-symbol "
                    "positions; limiting burst to one basket"
                ),
                requested=wanted,
            )
            wanted = 1
            sizing["count"] = 1
            sizing["account_slots"] = 1
        record(
            actions,
            "basket_plan",
            symbol=symbol,
            direction=direction,
            timeframe=signal.timeframe,
            **sizing,
        )
        if wanted <= 0:
            record(
                actions,
                "entry_skip",
                symbol=symbol,
                reason="adaptive sizer found no safe basket budget",
                **sizing,
            )
            return

        opened = 0

        for slot in range(max_slots):
            if opened >= wanted:
                break
            magic = self.baskets.magic_for(symbol, slot)
            if any(b.magic == magic for b in baskets):
                continue
            can_open, reason = self.baskets.can_open_basket(
                volume,
                entry_price,
                info,
                free_margin,
                account.leverage,
                global_volume,
            )
            if not can_open:
                record(
                    actions,
                    "entry_skip",
                    symbol=symbol,
                    basket=f"B{slot + 1}",
                    slot=slot,
                    reason=reason,
                )
                if "global volume" in reason:
                    break
                continue

            target_tp = self.baskets.compute_tp(
                direction,
                entry_price,
                signal.atr,
                info,
                tick,
                slot=slot,
            )
            result = self._place(
                symbol,
                direction,
                volume,
                target_tp,
                comment=(
                    f"{signal.timeframe or self.settings.timeframe} "
                    f"B{slot + 1}-L1"
                ),
                actions=actions,
                magic=magic,
                slot=slot,
            )
            if result is not None and not result.ok:
                # A rejected order should not burn the whole burst on the same
                # broker error, but it also must not pretend the basket exists.
                break

            opened += 1
            global_volume += volume
            margin = self.baskets.required_margin(
                volume, entry_price, info, account.leverage
            )
            free_margin -= margin * (
                1.0 + self.settings.free_margin_buffer
            )

        if opened:
            daily.bursts += 1
            record(
                actions,
                "burst_opened",
                symbol=symbol,
                direction=direction,
                timeframe=signal.timeframe,
                baskets=opened,
                day_bursts=daily.bursts,
                limit=self.settings.max_bursts_per_day,
            )
            self._rebalance_after_fill(
                symbol, {signal.timeframe: signal}, signal.atr, actions
            )

    def _update_basket_tp(
        self,
        symbol: str,
        basket: Basket,
        atr: float | None,
        info: SymbolInfo,
        tick: Tick,
        actions: list[dict],
    ) -> float:
        target_tp = self.baskets.basket_tp(basket, atr, info, tick)
        for position in basket.positions:
            if not self.baskets.needs_tp_update(position, target_tp, info):
                continue
            if self.settings.dry_run:
                record(
                    actions,
                    "tp_update",
                    symbol=symbol,
                    basket=basket.name,
                    slot=basket.slot,
                    ticket=position.ticket,
                    old_tp=round(position.tp, info.digits),
                    new_tp=round(target_tp, info.digits),
                    dry_run=True,
                )
                continue
            result = self.client.modify_position(
                position.ticket,
                position.sl,
                target_tp,
                symbol=symbol,
            )
            record(
                actions,
                "tp_update",
                symbol=symbol,
                basket=basket.name,
                slot=basket.slot,
                ticket=position.ticket,
                old_tp=round(position.tp, info.digits),
                new_tp=round(target_tp, info.digits),
                ok=result.ok,
                retcode=result.retcode,
            )
        return target_tp

    def _rebalance_after_fill(
        self,
        symbol: str,
        signals: dict[str, Any],
        fallback_atr: float | None,
        actions: list[dict],
    ) -> None:
        positions = self.client.get_positions(symbol=symbol)
        positions = [p for p in positions if p.magic in self.bot_magics]
        baskets = self.baskets.build_baskets(positions)
        info = self.client.get_symbol_info(symbol)
        tick = self.client.get_tick(symbol)
        for basket in self.baskets.baskets_for_symbol(baskets, symbol):
            basket_frame = basket.timeframe or self.settings.timeframe
            candidate = signals.get(basket_frame)
            atr = candidate.atr if candidate is not None else fallback_atr
            self._update_basket_tp(
                symbol, basket, atr, info, tick, actions
            )

    def _place(
        self,
        symbol: str,
        side: str,
        volume: float,
        tp: float,
        comment: str,
        actions: list[dict],
        magic: int | None = None,
        slot: int = 0,
    ) -> OrderResult | None:
        order_magic = int(
            magic if magic is not None else self.settings.magic
        )
        if self.settings.dry_run:
            record(
                actions,
                "open",
                symbol=symbol,
                side=side,
                volume=round(volume, 4),
                tp=round(tp, 5),
                comment=comment,
                magic=order_magic,
                slot=slot,
                dry_run=True,
            )
            return None

        result = self.client.place_order(
            symbol,
            side,
            volume,
            tp=tp,
            comment=comment,
            magic=order_magic,
        )
        record(
            actions,
            "open",
            symbol=symbol,
            side=side,
            volume=round(volume, 4),
            tp=round(tp, 5),
            comment=comment,
            magic=order_magic,
            slot=slot,
            ok=result.ok,
            retcode=result.retcode,
            order=result.order,
            fill_price=round(result.price, 5),
        )
        return result

    def _scan_timeframes(self, symbol: str):
        """Evaluate every configured timeframe for one symbol."""

        frames = self.settings.active_timeframes()
        signals: dict[str, Any] = {}
        candles_by_tf: dict[str, list] = {}
        trend_cache: dict[str, Any] = {}

        for frame in frames:
            candles = self.client.get_rates(
                symbol,
                self.settings.history_candles,
                timeframe=frame,
            )
            trend_frame = self.settings.trend_timeframe_for(frame)
            trend_candles = None
            if trend_frame:
                if trend_frame not in trend_cache:
                    trend_cache[trend_frame] = self._trend_candles(
                        symbol, trend_frame
                    )
                trend_candles = trend_cache[trend_frame]
            signals[frame] = self.strategy.evaluate(
                candles,
                trend_candles,
                timeframe=frame,
                trend_timeframe=trend_frame,
                symbol=symbol,
            )
            candles_by_tf[frame] = candles

        chosen = self._select_signal(signals)
        chart_frame = (
            self.settings.timeframe
            if self.settings.timeframe in candles_by_tf
            else frames[0]
        )
        return signals, candles_by_tf, chart_frame, chosen

    @staticmethod
    def _select_signal(signals: dict[str, Any]):
        """Pick the highest-timeframe actionable signal.

        Ties inside one timeframe go to the more stretched RSI.  A symbol only
        opens one burst at a time, so this is the arbitration rule.
        """

        actionable = [
            candidate
            for candidate in signals.values()
            if candidate.direction
        ]
        if not actionable:
            return None
        return max(
            actionable,
            key=lambda candidate: (
                TIMEFRAME_MINUTES.get(candidate.timeframe, 0),
                abs(
                    (candidate.rsi if candidate.rsi is not None else 50.0)
                    - 50.0
                ),
            ),
        )

    def _trend_candles(self, symbol: str, timeframe: str):
        trend = (timeframe or "").strip().upper()
        if not trend or trend in {"AUTO", "OFF", "NONE"}:
            return None
        count = max(
            self.settings.history_candles,
            self.settings.trend_ema_period * 4,
        )
        return self.client.get_rates(
            symbol,
            count,
            timeframe=trend,
        )

    def _session_ok(self) -> bool:
        window = self.settings.trade_hours_utc
        if not window:
            return True
        start_text, end_text = window.split("-")
        start_hour = int(start_text)
        end_hour = int(end_text)
        hour = datetime.now(timezone.utc).hour
        if start_hour == end_hour or (start_hour == 0 and end_hour == 24):
            return True
        if start_hour < end_hour:
            return start_hour <= hour < end_hour
        return hour >= start_hour or hour < end_hour

    def _spread_ok(self, tick: Tick, info: SymbolInfo) -> bool:
        if self.settings.max_spread_points <= 0:
            return True
        spread_points = tick.spread / info.point
        return spread_points <= self.settings.max_spread_points

    # ------------------------------------------------------------------
    # Circuit breaker and state
    # ------------------------------------------------------------------
    def _flatten_if_needed(self, actions: list[dict]) -> None:
        positions = self.client.get_positions()
        if self.settings.breaker_close_scope == "bot":
            positions = [
                p for p in positions if p.magic in self.bot_magics
            ]
        if not positions:
            return
        if self.settings.dry_run:
            record(
                actions,
                "close_all",
                scope=self.settings.breaker_close_scope,
                count=len(positions),
                dry_run=True,
            )
            return
        results = self.client.close_all(
            scope=self.settings.breaker_close_scope,
            magic=self.settings.magic,
            magics=self.bot_magics,
        )
        for position, result in results:
            record(
                actions,
                "close_all",
                scope=self.settings.breaker_close_scope,
                ticket=position.ticket,
                symbol=position.symbol,
                volume=round(position.volume, 4),
                ok=result.ok,
                retcode=result.retcode,
            )

    def _finish(
        self,
        state: dict,
        account: Account,
        daily: DailyState,
        actions: list[dict],
        started: float,
        started_at: str,
        status: str = "ok",
        errors: list[str] | None = None,
    ) -> dict:
        positions = self.client.get_positions()
        bot_positions = [
            p for p in positions if p.magic in self.bot_magics
        ]
        baskets = self.baskets.build_baskets(bot_positions)
        state["mode"] = self.mode
        state["account"] = account.to_dict()
        state["daily"] = daily.to_dict()
        state["baskets"] = [basket.to_dict() for basket in baskets]
        state["actions"] = (
            (state.get("actions") or [])[-99:] + actions[-99:]
        )[-100:]
        state["config"] = self.settings.public_snapshot()
        state["last_run"] = {
            "status": status,
            "kind": "trade",
            "error": None,
            "errors": errors or [],
            "started_at": started_at,
            "finished_at": utc_now_iso(),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "actions": len(actions),
        }
        self.store.append_history(state)
        self.store.save(state)
        self.logger.info(
            "Run %s: equity=%.2f balance=%.2f drawdown=%.2f%% baskets=%s "
            "actions=%s",
            status,
            account.equity,
            account.balance,
            daily.drawdown_pct,
            len(baskets),
            len(actions),
        )
        return state


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ultimate Flipper — MT5 martingale basket bot"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--once",
        action="store_true",
        help="connect, scan, trade once, write state.json and exit",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="connect and print account, signal and basket diagnostics",
    )
    mode.add_argument(
        "--flatten",
        action="store_true",
        help="close every position, reset the daily breaker and exit",
    )
    mode.add_argument(
        "--simulate",
        action="store_true",
        help="run the deterministic local simulator",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=40,
        help="simulator steps (default: 40)",
    )
    parser.add_argument(
        "--max-seconds",
        type=int,
        default=0,
        help="stop the continuous loop after N seconds (0 = run forever)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="override DRY_RUN=false for this process",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="override DRY_RUN=true for this process",
    )
    parser.add_argument("--symbols", help="comma-separated symbols")
    parser.add_argument("--state", help="state JSON path")
    parser.add_argument("--log", help="log file path")
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the resulting state as JSON",
    )
    return parser


def settings_for_args(args: argparse.Namespace) -> Settings:
    settings = Settings.from_env()
    overrides: dict[str, Any] = {}
    if args.live:
        overrides["dry_run"] = False
    if args.dry_run:
        overrides["dry_run"] = True
    if args.symbols:
        overrides["symbols"] = parse_symbols(args.symbols)
    if args.state:
        overrides["state_file"] = args.state
    if args.log:
        overrides["log_file"] = args.log
    if args.simulate:
        overrides["dry_run"] = False
        if not args.state:
            overrides["state_file"] = "state.sim.json"
        if not args.log:
            overrides["log_file"] = "logs/sim.log"
    return settings.with_overrides(**overrides)


def print_state_summary(state: dict) -> None:
    account = state.get("account") or {}
    daily = state.get("daily") or {}
    baskets = state.get("baskets") or []
    last_run = state.get("last_run") or {}
    print(
        json.dumps(
            {
                "status": last_run.get("status"),
                "mode": state.get("mode"),
                "equity": account.get("equity"),
                "balance": account.get("balance"),
                "drawdown_pct": daily.get("drawdown_pct"),
                "halted": daily.get("halted"),
                "baskets": baskets,
                "actions": state.get("actions", [])[-10:],
                "error": last_run.get("error"),
            },
            indent=2,
            default=str,
        )
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = settings_for_args(args)

    try:
        settings.validate(require_credentials=not args.simulate)
    except ValueError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    logger = build_logger(settings)
    store = StateStore(settings.state_file)

    if args.flatten:
        client = MT5Client(settings, logger)
        try:
            client.connect(require_trading=True)
            account = client.get_account()
            results = client.close_all(scope="all")
            closed = [
                {
                    "ticket": position.ticket,
                    "symbol": position.symbol,
                    "volume": round(position.volume, 4),
                    "ok": result.ok,
                    "retcode": result.retcode,
                }
                for position, result in results
            ]
            account = client.get_account()
            state = store.load()
            # Realised balance, not equity: floating P/L disappears the moment
            # the positions close and would otherwise fake a drawdown.
            equity = float(account.balance)
            state["daily"] = {
                "date": datetime.now(timezone.utc).date().isoformat(),
                "start_equity": equity,
                "peak_equity": equity,
                "drawdown_pct": 0.0,
                "halted": False,
                "halt_reason": "",
                "halt_time": None,
                "bursts": 0,
            }
            state["baskets"] = []
            state["actions"] = [
                {
                    "time": utc_now_iso(),
                    "action": "manual_flatten",
                    "count": len(closed),
                    "equity": round(equity, 2),
                }
            ]
            state["updated_at"] = utc_now_iso()
            store.save(state)
            print(json.dumps({"closed": closed, "equity": equity}, indent=2))
            return 0
        except Exception as exc:
            message = redact(str(exc), [settings.mt5_password])
            logger.error("flatten failed: %s", message)
            print(f"flatten failed: {message}", file=sys.stderr)
            return 1
        finally:
            client.shutdown()

    if args.check:
        client = MT5Client(settings, logger)
        bot = FlipperBot(settings, client, store, logger, mode="check")
        started = time.monotonic()
        started_at = utc_now_iso()
        try:
            report = bot.run_check()
        except Exception as exc:
            message = redact(str(exc), [settings.mt5_password])
            logger.error("check failed: %s", message)
            save_check_state(
                store, settings, None, message, started, started_at
            )
            print(f"check failed: {message}", file=sys.stderr)
            return 1
        save_check_state(
            store, settings, report, None, started, started_at
        )
        print(json.dumps(report, indent=2, default=str))
        return 0

    if args.simulate:
        simulator = SimulatedMT5Client(settings, logger)
        bot = FlipperBot(settings, simulator, store, logger, mode="simulate")
        initial_balance = simulator.balance
        for step in range(1, max(1, args.steps) + 1):
            try:
                state = bot.run_once()
            except Exception as exc:
                logger.exception("Simulation step %s failed: %s", step, exc)
                return 1
            account = state.get("account") or {}
            baskets = state.get("baskets") or []
            logger.info(
                "sim step=%s index=%s equity=%s balance=%s baskets=%s",
                step,
                simulator.index,
                account.get("equity"),
                account.get("balance"),
                len(baskets),
            )
            simulator.advance()
        final = store.load()
        print_state_summary(final)
        final_account = final.get("account") or {}
        realized = float(final_account.get("balance", initial_balance)) - initial_balance
        print(f"\nsimulated realized P/L: {realized:.2f}")
        return 0

    client = MT5Client(settings, logger)
    bot = FlipperBot(
        settings,
        client,
        store,
        logger,
        mode="dry_run" if settings.dry_run else "live",
    )

    if args.once:
        try:
            state = bot.run_once()
        except MT5Error as exc:
            logger.error("run failed: %s", exc)
            return 1
        except Exception as exc:
            logger.exception("run failed: %s", exc)
            return 1
        if args.json:
            print(json.dumps(state, indent=2, default=str))
        else:
            print_state_summary(state)
        return 0

    deadline = (
        time.monotonic() + args.max_seconds
        if args.max_seconds and args.max_seconds > 0
        else None
    )
    logger.info(
        "Starting loop: interval=%ss max_seconds=%s dry_run=%s symbols=%s",
        settings.loop_interval,
        args.max_seconds or "unlimited",
        settings.dry_run,
        ",".join(settings.symbols),
    )
    try:
        while True:
            try:
                state = bot.run_once()
                print_state_summary(state)
            except Exception as exc:
                logger.exception("Loop iteration failed: %s", exc)
            if deadline is not None and time.monotonic() >= deadline:
                logger.info("Continuous run duration reached; stopping cleanly")
                break
            time.sleep(max(5, settings.loop_interval))
    except KeyboardInterrupt:
        logger.info("Stopped by user")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
