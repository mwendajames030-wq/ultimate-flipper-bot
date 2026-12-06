"""Native Windows MetaTrader 5 client.

The MetaTrader5 package is imported lazily so the strategy, basket math,
simulator and dashboard tests run on Linux/macOS/Termux without the wheel.
"""

from __future__ import annotations

import ctypes
import logging
import os
import time
from typing import Any

from config import Settings
from core.models import Account, Candle, OrderResult, Position, SymbolInfo, Tick

TIMEFRAME_NAMES = {
    "M1": "TIMEFRAME_M1",
    "M5": "TIMEFRAME_M5",
    "M15": "TIMEFRAME_M15",
    "M30": "TIMEFRAME_M30",
    "H1": "TIMEFRAME_H1",
    "H4": "TIMEFRAME_H4",
    "D1": "TIMEFRAME_D1",
    "W1": "TIMEFRAME_W1",
}

SUCCESS_RETCODES = {10008, 10009, 10010}
INVALID_FILLING = 10030


class MT5Error(RuntimeError):
    pass


class MT5ConnectionError(MT5Error):
    pass


class MT5TradingDisabled(MT5Error):
    pass


class MT5DataError(MT5Error):
    pass


def _load_mt5(settings: Settings | None = None) -> Any:
    """Load the native Windows package or the Linux RPC bridge."""

    host = settings.mt5_rpc_host if settings else os.environ.get("MT5_RPC_HOST", "")
    if host:
        try:
            from mt5linux import MetaTrader5 as RpcMetaTrader5  # type: ignore
        except ImportError as exc:
            raise MT5Error(
                "mt5linux is not installed. Run: pip install mt5linux"
            ) from exc
        port = settings.mt5_rpc_port if settings else int(
            os.environ.get("MT5_RPC_PORT", "8001")
        )
        return RpcMetaTrader5(host=host, port=port)

    try:
        import MetaTrader5 as mt5  # type: ignore
    except ImportError as exc:  # pragma: no cover - Windows only
        raise MT5Error(
            "MetaTrader5 is not installed. Run: pip install MetaTrader5"
        ) from exc
    return mt5


class MT5Client:
    def __init__(
        self,
        settings: Settings,
        logger: logging.Logger | None = None,
        mt5_module: Any | None = None,
    ):
        self.settings = settings
        self.logger = logger or logging.getLogger("flipper.mt5")
        self.mt5 = mt5_module or _load_mt5(settings)
        self.connected = False
        self.account: Account | None = None

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def connect(self, require_trading: bool = True) -> Account:
        if self.settings.mt5_rpc_host:
            kwargs: dict[str, Any] = {
                "login": int(self.settings.mt5_login or 0),
                "password": self.settings.mt5_password,
                "server": self.settings.mt5_server,
            }
        else:
            kwargs = {
                "login": int(self.settings.mt5_login or 0),
                "password": self.settings.mt5_password,
                "server": self.settings.mt5_server,
                "timeout": self.settings.mt5_timeout_ms,
                "portable": self.settings.mt5_portable,
            }
            if self.settings.mt5_path:
                kwargs["path"] = self.settings.mt5_path

        last_error: Any = None
        attempts = max(1, self.settings.mt5_connect_retries)
        for attempt in range(1, attempts + 1):
            try:
                initialized = self.mt5.initialize(**kwargs)
            except TypeError:
                # Older builds do not accept every keyword.
                for key in ("portable", "timeout", "path"):
                    kwargs.pop(key, None)
                initialized = self.mt5.initialize(**kwargs)
            except Exception as exc:  # pragma: no cover - terminal specific
                last_error = exc
                initialized = False

            if initialized:
                break

            last_error = self.mt5.last_error()
            self.logger.warning(
                "MT5 initialize failed (attempt %s/%s): %s",
                attempt,
                attempts,
                last_error,
            )
            try:
                self.mt5.shutdown()
            except Exception:
                pass
            if attempt < attempts:
                time.sleep(min(15, 3 * attempt))

        if not initialized:
            raise MT5ConnectionError(
                f"MT5 initialize failed after {attempts} attempts: {last_error}"
            )

        account_info = self.mt5.account_info()
        if account_info is None:
            self.mt5.shutdown()
            raise MT5ConnectionError(
                f"MT5 connected but account_info() returned None: "
                f"{self.mt5.last_error()}"
            )

        self.connected = True
        self.account = Account.from_mt5(account_info)
        terminal = self.terminal_info()
        self.logger.info(
            "Connected: login=%s server=%s balance=%.2f equity=%.2f "
            "build=%s trade_allowed=%s tradeapi_disabled=%s",
            self.account.login,
            self.account.server,
            self.account.balance,
            self.account.equity,
            terminal.get("build"),
            terminal.get("trade_allowed"),
            terminal.get("tradeapi_disabled"),
        )

        if require_trading:
            self._ensure_trading_ready()

        for symbol in self.settings.symbols:
            self.ensure_symbol(symbol)

        return self.account

    def _ensure_trading_ready(self) -> None:
        terminal = self.terminal_info()
        if not terminal.get("trade_allowed", False):
            self.logger.warning(
                "AutoTrading is off. Attempting a best-effort Ctrl+E toggle."
            )
            self.try_enable_autotrading()
            time.sleep(1.5)
            terminal = self.terminal_info()

        if not terminal.get("trade_allowed", False):
            raise MT5TradingDisabled(
                "AutoTrading is disabled in the terminal. Enable the AlgoTrading "
                "toolbar button (Ctrl+E) or set [Experts] AllowLiveTrading=1 and "
                "Enabled=1 in the startup config."
            )

        if terminal.get("tradeapi_disabled", False):
            raise MT5TradingDisabled(
                "The Python trade API is disabled. Set [Experts] Api=0 in the "
                "MT5 startup config (Tools > Options > Expert Advisors > "
                "Disable automatic trading through the external Python API)."
            )

    def try_enable_autotrading(self) -> bool:
        """Best-effort Ctrl+E to the MT5 window.  Returns the new state."""

        if os.name != "nt":
            return False
        try:
            from ctypes import wintypes

            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            found: list[int] = []

            @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
            def _enumerate(hwnd, _lparam):
                length = user32.GetWindowTextLengthW(hwnd)
                if length:
                    buffer = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buffer, length + 1)
                    if "MetaTrader" in buffer.value:
                        found.append(hwnd)
                        return False
                return True

            user32.EnumWindows(_enumerate, 0)
            if not found:
                self.logger.warning("No MetaTrader window found for Ctrl+E")
                return False

            hwnd = found[0]
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.5)
            VK_CONTROL, VK_E, KEYUP = 0x11, 0x45, 0x0002
            user32.keybd_event(VK_CONTROL, 0, 0, 0)
            user32.keybd_event(VK_E, 0, 0, 0)
            user32.keybd_event(VK_E, 0, KEYUP, 0)
            user32.keybd_event(VK_CONTROL, 0, KEYUP, 0)
            time.sleep(1.0)
            terminal = self.terminal_info()
            return bool(terminal.get("trade_allowed", False))
        except Exception as exc:  # pragma: no cover - Windows only
            self.logger.warning("AutoTrading toggle failed: %s", exc)
            return False

    def terminal_info(self) -> dict:
        info = self.mt5.terminal_info()
        if info is None:
            return {}
        if isinstance(info, dict):
            return dict(info)
        try:
            return dict(info._asdict())
        except AttributeError:
            return {}

    def check_trading_ready(self) -> dict:
        terminal = self.terminal_info()
        return {
            "connected": bool(terminal.get("connected", False)),
            "trade_allowed": bool(terminal.get("trade_allowed", False)),
            "tradeapi_disabled": bool(terminal.get("tradeapi_disabled", False)),
            "build": terminal.get("build"),
            "path": terminal.get("path"),
            "data_path": terminal.get("data_path"),
        }

    def ensure_symbol(self, symbol: str) -> None:
        selected = self.mt5.symbol_select(symbol, True)
        if not selected:
            self.logger.warning(
                "symbol_select(%s) returned False: %s",
                symbol,
                self.mt5.last_error(),
            )

    # ------------------------------------------------------------------
    # Market data
    # ------------------------------------------------------------------
    def timeframe(self, name: str | None = None) -> int:
        label = (name or self.settings.timeframe).upper()
        attribute = TIMEFRAME_NAMES.get(label)
        if not attribute or not hasattr(self.mt5, attribute):
            raise MT5DataError(f"Unsupported timeframe: {label}")
        return int(getattr(self.mt5, attribute))

    def get_rates(
        self,
        symbol: str,
        count: int | None = None,
        timeframe: str | None = None,
    ) -> list[Candle]:
        count = count or self.settings.history_candles
        rates = self.mt5.copy_rates_from_pos(
            symbol, self.timeframe(timeframe), 0, count
        )
        if rates is None:
            raise MT5DataError(
                f"copy_rates_from_pos({symbol}) failed: {self.mt5.last_error()}"
            )
        candles = [Candle.from_row(row) for row in rates]
        candles = [c for c in candles if c.close > 0]
        if not candles:
            raise MT5DataError(f"No candles returned for {symbol}")
        if len(candles) < count:
            self.logger.debug(
                "Requested %s candles for %s, received %s",
                count,
                symbol,
                len(candles),
            )
        return candles

    def get_tick(self, symbol: str) -> Tick:
        tick = self.mt5.symbol_info_tick(symbol)
        if tick is None:
            raise MT5DataError(
                f"symbol_info_tick({symbol}) failed: {self.mt5.last_error()}"
            )
        parsed = Tick.from_mt5(tick)
        if parsed.bid <= 0 or parsed.ask <= 0:
            raise MT5DataError(f"Invalid tick for {symbol}: bid={parsed.bid} ask={parsed.ask}")
        return parsed

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        info = self.mt5.symbol_info(symbol)
        if info is None:
            raise MT5DataError(
                f"symbol_info({symbol}) failed: {self.mt5.last_error()}"
            )
        return SymbolInfo.from_mt5(info)

    def get_account(self) -> Account:
        info = self.mt5.account_info()
        if info is None:
            raise MT5ConnectionError(
                f"account_info() failed: {self.mt5.last_error()}"
            )
        self.account = Account.from_mt5(info)
        return self.account

    # ------------------------------------------------------------------
    # Positions
    # ------------------------------------------------------------------
    def get_positions(
        self, symbol: str | None = None, magic: int | None = None
    ) -> list[Position]:
        if symbol:
            raw = self.mt5.positions_get(symbol=symbol)
        else:
            raw = self.mt5.positions_get()
        if raw is None:
            error = self.mt5.last_error()
            # An empty result is normal; a genuine error is not.
            if error and error[0] not in (0, 1):
                self.logger.warning("positions_get failed: %s", error)
            return []
        positions = [Position.from_mt5(item) for item in raw]
        if magic is not None:
            positions = [p for p in positions if p.magic == magic]
        return positions

    def find_position(self, ticket: int) -> Position | None:
        for position in self.get_positions():
            if position.ticket == ticket:
                return position
        return None

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------
    def _filling_modes(self) -> list[int]:
        modes: list[int] = []
        for name in ("ORDER_FILLING_IOC", "ORDER_FILLING_FOK", "ORDER_FILLING_RETURN"):
            if hasattr(self.mt5, name):
                modes.append(int(getattr(self.mt5, name)))
        return modes or [0]

    def _send_with_filling(self, request: dict) -> OrderResult:
        last = OrderResult(ok=False, comment="no filling mode attempted")
        for filling in self._filling_modes():
            request["type_filling"] = filling
            try:
                raw = self.mt5.order_send(request)
            except Exception as exc:  # pragma: no cover - terminal specific
                last = OrderResult(ok=False, comment=str(exc))
                continue
            result = OrderResult.from_mt5(raw, SUCCESS_RETCODES)
            if result.ok:
                return result
            last = result
            if result.retcode != INVALID_FILLING:
                break
        return last

    def place_order(
        self,
        symbol: str,
        side: str,
        volume: float,
        sl: float = 0.0,
        tp: float = 0.0,
        comment: str = "flipper",
        magic: int | None = None,
    ) -> OrderResult:
        side = side.upper()
        if side not in {"BUY", "SELL"}:
            raise ValueError(f"Invalid side: {side}")
        if volume <= 0:
            raise ValueError("Order volume must be positive")

        info = self.get_symbol_info(symbol)
        tick = self.get_tick(symbol)
        price = tick.ask if side == "BUY" else tick.bid
        order_type = (
            self.mt5.ORDER_TYPE_BUY if side == "BUY" else self.mt5.ORDER_TYPE_SELL
        )
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(volume),
            "type": order_type,
            "price": round(price, info.digits),
            "deviation": int(self.settings.deviation),
            "magic": int(magic if magic is not None else self.settings.magic),
            "comment": comment[:31],
            "type_time": self.mt5.ORDER_TIME_GTC,
        }
        if sl > 0:
            request["sl"] = round(sl, info.digits)
        if tp > 0:
            request["tp"] = round(tp, info.digits)

        result = self._send_with_filling(request)
        if result.ok:
            self.logger.info(
                "Order filled: %s %s %.4f @ %.5f ticket=%s",
                side,
                symbol,
                result.volume or volume,
                result.price or price,
                result.order,
            )
        else:
            self.logger.error(
                "Order rejected: %s %s %.4f retcode=%s comment=%s",
                side,
                symbol,
                volume,
                result.retcode,
                result.comment,
            )
        return result

    def modify_position(
        self,
        ticket: int,
        sl: float = 0.0,
        tp: float = 0.0,
        symbol: str | None = None,
    ) -> OrderResult:
        position = None
        if symbol is None:
            position = self.find_position(ticket)
            if position is None:
                return OrderResult(ok=False, comment=f"position {ticket} not found")
            symbol = position.symbol
        info = self.get_symbol_info(symbol)
        request = {
            "action": self.mt5.TRADE_ACTION_SLTP,
            "symbol": symbol,
            "position": int(ticket),
            "sl": round(sl, info.digits) if sl > 0 else 0.0,
            "tp": round(tp, info.digits) if tp > 0 else 0.0,
            "magic": int(self.settings.magic),
        }
        try:
            raw = self.mt5.order_send(request)
        except Exception as exc:  # pragma: no cover - terminal specific
            return OrderResult(ok=False, comment=str(exc))
        result = OrderResult.from_mt5(raw, SUCCESS_RETCODES)
        if result.ok:
            self.logger.info(
                "Position %s protected: sl=%s tp=%s", ticket, request["sl"], request["tp"]
            )
        else:
            self.logger.warning(
                "modify_position(%s) failed: retcode=%s comment=%s",
                ticket,
                result.retcode,
                result.comment,
            )
        return result

    def close_position(
        self, position: Position | int, comment: str = "flipper close"
    ) -> OrderResult:
        if isinstance(position, int):
            found = self.find_position(position)
            if found is None:
                return OrderResult(ok=False, comment=f"position {position} not found")
            position = found

        info = self.get_symbol_info(position.symbol)
        tick = self.get_tick(position.symbol)
        closing_side = "SELL" if position.side == "BUY" else "BUY"
        price = tick.bid if closing_side == "SELL" else tick.ask
        order_type = (
            self.mt5.ORDER_TYPE_SELL
            if closing_side == "SELL"
            else self.mt5.ORDER_TYPE_BUY
        )
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": position.symbol,
            "volume": float(position.volume),
            "type": order_type,
            "position": int(position.ticket),
            "price": round(price, info.digits),
            "deviation": int(self.settings.deviation),
            "magic": int(position.magic or self.settings.magic),
            "comment": comment[:31],
            "type_time": self.mt5.ORDER_TIME_GTC,
        }
        result = self._send_with_filling(request)
        if result.ok:
            self.logger.info(
                "Closed position %s %s %.4f", position.ticket, position.symbol, position.volume
            )
        else:
            self.logger.error(
                "Close failed for %s: retcode=%s comment=%s",
                position.ticket,
                result.retcode,
                result.comment,
            )
        return result

    def close_all(
        self,
        scope: str = "bot",
        magic: int | None = None,
        magics: set[int] | None = None,
    ) -> list[tuple[Position, OrderResult]]:
        positions = self.get_positions()
        if scope == "bot":
            if magics is not None:
                positions = [p for p in positions if p.magic in magics]
            else:
                magic = magic if magic is not None else self.settings.magic
                positions = [p for p in positions if p.magic == magic]
        results: list[tuple[Position, OrderResult]] = []
        for position in positions:
            try:
                results.append((position, self.close_position(position)))
            except Exception as exc:  # pragma: no cover - terminal specific
                self.logger.exception("Failed closing %s: %s", position.ticket, exc)
                results.append((position, OrderResult(ok=False, comment=str(exc))))
        return results

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        try:
            self.mt5.shutdown()
        except Exception:
            pass
        self.connected = False

    def __enter__(self) -> "MT5Client":
        self.connect(require_trading=not self.settings.dry_run)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.shutdown()
