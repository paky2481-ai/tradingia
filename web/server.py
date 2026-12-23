"""TradingIA — backend web aiohttp per la SPA in `web/static/`.

Espone API JSON locali e riusa i moduli reali del progetto:
data feed, indicatori, pattern detector, backtester, allocation engine e
TradingEngine. Gli ordini passano dal SignalBus e sono accettati solo a
motore attivo; la modalità di default è PAPER.

Avvio:
    python -m web.server --host 127.0.0.1 --port 8080
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import re
import sys
import time
from collections import deque
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

from aiohttp import web

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
MAX_EVENTS = 500
MAX_OHLCV_LIMIT = 2000
MAX_BACKTEST_DAYS = 3650
ALLOCATION_CACHE_SECONDS = 300
VALID_TIMEFRAMES = {"1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"}
VALID_STRATEGIES = {
    "trend_following",
    "mean_reversion",
    "breakout",
    "scalping",
    "ai_ensemble",
}
PREVIEW_PREFIX_RE = re.compile(r"^/preview/[^/]+(?=/|$)")


def strip_preview_prefix(path: str) -> str:
    """Rimuove il prefisso di anteprima `/preview/<id>` da un path.

    Il reverse proxy dell'anteprima inoltra il path completo; l'app deve
    continuare a rispondere come se servisse dalla root.
    """
    stripped = PREVIEW_PREFIX_RE.sub("", path or "/")
    return stripped if stripped.startswith("/") else "/" + stripped


# ─────────────────────────────────────────────────────────────────────────────
# Serializzazione JSON-safe
# ─────────────────────────────────────────────────────────────────────────────

def json_safe(value: Any) -> Any:
    """Converte valori numpy/pandas/datetime in primitive JSON-serializzabili."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    if hasattr(value, "item") and callable(value.item):
        try:
            return json_safe(value.item())
        except Exception:
            pass
    if hasattr(value, "tolist") and callable(value.tolist):
        try:
            return json_safe(value.tolist())
        except Exception:
            pass
    if hasattr(value, "isoformat") and callable(value.isoformat):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)


def error_response(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


# ─────────────────────────────────────────────────────────────────────────────
# App
# ─────────────────────────────────────────────────────────────────────────────

class TradingWebApp:
    """Stato condiviso e handler API della web app."""

    def __init__(
        self,
        default_capital: float = 1000.0,
        default_mode: str = "paper",
    ) -> None:
        self.default_capital = float(default_capital)
        self.default_mode = str(default_mode).strip().lower()
        if self.default_mode not in ("paper", "live"):
            raise ValueError("default_mode deve essere paper o live")
        self.engine = None
        self.engine_task: Optional[asyncio.Task] = None
        self.event_log: Deque[Dict[str, Any]] = deque(maxlen=MAX_EVENTS)
        self.current_scan_symbol: Optional[str] = None
        self.current_scan_loop: Optional[str] = None
        self.last_status: Dict[str, Any] = {}
        self._allocation_engine = None
        self._allocation_updated_at = 0.0
        self._allocation_snapshot: Dict[str, Any] = {}

    # ── Eventi SignalBus ──────────────────────────────────────────────────

    def record_event(self, event_type: str, message: str, **extra: Any) -> None:
        entry = {
            "type": event_type,
            "time": datetime.now(timezone.utc).isoformat(),
            "msg": message,
        }
        entry.update({k: json_safe(v) for k, v in extra.items()})
        self.event_log.append(entry)

    def _connect_bus(self) -> None:
        from core.signal_bus import get_bus

        bus = get_bus()
        qt = bus.qt

        qt.log_message.connect(self._on_log)
        qt.scan_result.connect(self._on_scan_result)
        qt.trade_opened.connect(self._on_trade_opened)
        qt.trade_closed.connect(self._on_trade_closed)
        qt.position_update.connect(self._on_position_update)
        qt.trend_alert.connect(self._on_trend_alert)
        qt.pattern_alert.connect(self._on_pattern_alert)
        qt.ai_result.connect(self._on_ai_result)
        qt.engine_status.connect(self._on_engine_status)
        qt.current_scan_symbol.connect(self._on_current_scan_symbol)
        qt.loop_heartbeat.connect(self._on_loop_heartbeat)

    def _on_log(self, message: str, color: str = "#8b949e") -> None:
        self.record_event("log", str(message), color=color)

    def _on_scan_result(self, ev: Any) -> None:
        self.record_event(
            "scan_result",
            f"{ev.display}: {str(ev.direction).upper()} conf={ev.confidence:.2f} — {ev.reason}",
            symbol=ev.symbol,
            display=ev.display,
            direction=ev.direction,
            confidence=ev.confidence,
            strategy=ev.strategy,
            reason=ev.reason,
        )

    def _on_trade_opened(self, ev: Any) -> None:
        self.record_event(
            "trade_opened",
            f"Trade aperto: {ev.display} {ev.direction.upper()} @ {ev.entry_price}",
            symbol=ev.symbol,
            display=ev.display,
            direction=ev.direction,
            quantity=ev.quantity,
            entry_price=ev.entry_price,
            stop_loss=ev.stop_loss,
            take_profit=ev.take_profit,
            strategy=ev.strategy,
        )

    def _on_trade_closed(self, ev: Any) -> None:
        self.record_event(
            "trade_closed",
            f"Trade chiuso: {ev.display} P&L {ev.pnl:+.2f} ({ev.reason})",
            symbol=ev.symbol,
            display=ev.display,
            direction=ev.direction,
            pnl=ev.pnl,
            reason=ev.reason,
        )

    def _on_position_update(self, ev: Any) -> None:
        self.record_event(
            "position_update",
            f"{ev.display}: P&L {ev.unrealized_pnl:+.2f}",
            symbol=ev.symbol,
            direction=ev.direction,
            current_price=ev.current_price,
            unrealized_pnl=ev.unrealized_pnl,
            pnl_pct=ev.pnl_pct,
        )

    def _on_trend_alert(self, ev: Any) -> None:
        self.record_event(
            "trend_alert",
            f"Trend alert {ev.display}: {ev.description}",
            symbol=ev.symbol,
            display=ev.display,
            alert_type=ev.alert_type,
            confidence=ev.confidence,
            timeframe=ev.timeframe,
        )

    def _on_pattern_alert(self, ev: Any) -> None:
        self.record_event(
            "pattern_alert",
            f"Pattern {ev.pattern_name} {ev.status} ({ev.direction})",
            symbol=ev.symbol,
            pattern=ev.pattern_name,
            direction=ev.direction,
            status=ev.status,
            confidence=ev.confidence,
            timeframe=ev.timeframe,
            target_price=ev.target_price,
        )

    def _on_ai_result(self, ev: Any) -> None:
        self.record_event(
            "ai_result",
            f"AI {ev.symbol}: {ev.regime} H={ev.hurst:.3f} → {ev.prediction}",
            symbol=ev.symbol,
            regime=ev.regime,
            hurst=ev.hurst,
            confidence=ev.confidence,
            prediction=ev.prediction,
            strategy=ev.strategy,
        )

    def _on_engine_status(self, ev: Any) -> None:
        self.last_status = json_safe({
            "running": ev.running,
            "mode": ev.mode,
            "equity": ev.equity,
            "daily_pnl": ev.daily_pnl,
            "drawdown_pct": ev.drawdown_pct,
            "open_positions": ev.open_positions,
            "total_return_pct": ev.total_return_pct,
            "last_scan": ev.last_scan,
        })

    def _on_current_scan_symbol(self, symbol: str, loop_name: str) -> None:
        self.current_scan_symbol = symbol or None
        self.current_scan_loop = loop_name or None

    def _on_loop_heartbeat(self, loop_name: str) -> None:
        self.record_event("heartbeat", f"Loop attivo: {loop_name}", loop=loop_name)

    # ── Lifecycle aiohttp ─────────────────────────────────────────────────

    async def on_startup(self, app: web.Application) -> None:
        self._connect_bus()

    async def on_cleanup(self, app: web.Application) -> None:
        await self.stop_engine()
        try:
            from data.feed import data_feed
            await data_feed.close()
        except Exception:
            pass

    # ── Engine ────────────────────────────────────────────────────────────

    @property
    def engine_running(self) -> bool:
        return bool(self.engine is not None and self.engine.is_running())

    @staticmethod
    def live_allowed() -> bool:
        """Il live trading via web resta opt-in esplicito."""
        return str(os.getenv("TRADINGIA_WEB_ALLOW_LIVE", "")).strip().lower() in (
            "1", "true", "yes", "on",
        )

    async def start_engine(self, capital: float = 1000.0, mode: str = "paper") -> None:
        if self.engine_running:
            return
        if mode not in ("paper", "live"):
            raise ValueError("mode deve essere paper o live")
        if mode == "live" and not self.live_allowed():
            raise PermissionError("Modalità live non consentita su questa istanza web")

        from core.engine import TradingEngine

        broker = None
        if mode == "live":
            from config.settings import settings
            from main import _create_broker

            if settings.broker.active_broker == "paper":
                raise RuntimeError(
                    "BROKER_ACTIVE_BROKER=paper: nessun broker live configurato"
                )
            broker = _create_broker()
            if broker is None:
                raise RuntimeError("Nessun broker live configurato")

        self.engine = TradingEngine(capital=capital, mode=mode, broker=broker)
        self.engine_task = asyncio.create_task(self.engine.run())
        self.record_event("engine", f"Motore avviato in modalità {mode.upper()}")

    async def stop_engine(self) -> None:
        if self.engine is not None:
            try:
                await self.engine.stop()
            except Exception:
                pass
        if self.engine_task is not None and not self.engine_task.done():
            self.engine_task.cancel()
            try:
                await self.engine_task
            except (asyncio.CancelledError, Exception):
                pass
        self.engine_task = None
        self.engine = None
        self.record_event("engine", "Motore fermato")

    # ── Helper dati ───────────────────────────────────────────────────────

    @staticmethod
    def _instruments() -> List[Dict[str, Any]]:
        from core.engine import INSTRUMENTS

        return [
            {
                "symbol": symbol,
                "display": display,
                "strategy": strategy,
                "asset_class": asset_class,
            }
            for symbol, (display, strategy, asset_class, _pip) in INSTRUMENTS.items()
        ]

    @staticmethod
    def _asset_type(symbol: str) -> str:
        from config.settings import settings

        return settings.asset_type_map.get(symbol, "stock")

    @staticmethod
    async def _fetch_ohlcv(symbol: str, timeframe: str, limit: int):
        from data.feed import data_feed

        return await data_feed.get_ohlcv(symbol, timeframe, limit=limit)

    # ── Handler: health / status ──────────────────────────────────────────

    async def health(self, request: web.Request) -> web.Response:
        from config.settings import settings

        return web.json_response({
            "status": "ok",
            "ok": True,
            "version": settings.version,
            "backend": "aiohttp",
            "engine_running": self.engine_running,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

    async def status(self, request: web.Request) -> web.Response:
        payload: Dict[str, Any] = {
            "engine_running": self.engine_running,
            "running": self.engine_running,
            "mode": self.engine.mode if self.engine is not None else "paper",
            "broker": self.engine.broker.name if self.engine is not None else "paper",
            "broker_connected": self.engine_running,
            "equity": None,
            "cash": None,
            "daily_pnl": None,
            "drawdown_pct": None,
            "open_positions": 0,
            "total_return_pct": None,
            "current_scan_symbol": self.current_scan_symbol,
            "scan_symbol": self.current_scan_symbol,
            "scan_loop": self.current_scan_loop,
            "symbols_in_scan": [i["symbol"] for i in self._instruments()],
            "last_scan": None,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        if self.engine is not None:
            payload.update(self.last_status)
            payload["engine_running"] = self.engine_running
            payload["running"] = self.engine_running
            payload["mode"] = self.engine.mode
            payload["broker"] = self.engine.broker.name
            payload["current_scan_symbol"] = self.current_scan_symbol
            payload["scan_symbol"] = self.current_scan_symbol
            payload["scan_loop"] = self.current_scan_loop
            try:
                account = await self.engine.broker.get_account()
                payload["equity"] = account.equity
                payload["cash"] = account.cash
                start_equity = float(self.engine._start_equity or 0)
                if start_equity > 0:
                    payload["total_return_pct"] = (
                        (float(account.equity) - start_equity) / start_equity * 100
                    )
            except Exception:
                pass
            payload["daily_pnl"] = self.engine.get_daily_pnl()
            payload["drawdown_pct"] = self.engine.risk.drawdown_pct
            payload["open_positions"] = len(self.engine._positions)

        return web.json_response(json_safe(payload))

    # ── Handler: strumenti e quotazioni ──────────────────────────────────

    async def instruments(self, request: web.Request) -> web.Response:
        return web.json_response({"instruments": self._instruments()})

    async def quotes(self, request: web.Request) -> web.Response:
        from data.feed import data_feed

        symbols = [i["symbol"] for i in self._instruments()]
        try:
            raw = await asyncio.wait_for(
                data_feed.get_multiple_quotes(symbols), timeout=25
            )
        except Exception:
            raw = {}

        display_map = {i["symbol"]: i["display"] for i in self._instruments()}
        quotes = []
        for symbol in symbols:
            q = raw.get(symbol) or {}
            price = q.get("price")
            open_price = q.get("open")
            change = None
            change_pct = None
            if price is not None and open_price:
                change = float(price) - float(open_price)
                change_pct = change / float(open_price) * 100
            quotes.append({
                "symbol": symbol,
                "display": display_map.get(symbol, symbol),
                "price": price,
                "open": open_price,
                "high": q.get("high"),
                "low": q.get("low"),
                "volume": q.get("volume"),
                "change": change,
                "change_pct": change_pct,
                "timestamp": q.get("timestamp"),
            })
        return web.json_response({"quotes": json_safe(quotes)})

    async def ohlcv(self, request: web.Request) -> web.Response:
        symbol = request.query.get("symbol", "").strip()
        timeframe = request.query.get("timeframe", "1h").strip().lower()
        if not symbol:
            return error_response("Parametro symbol mancante")
        if timeframe not in VALID_TIMEFRAMES:
            return error_response(f"Timeframe non valido: {timeframe}")
        try:
            limit = int(request.query.get("limit", "300"))
        except ValueError:
            return error_response("Parametro limit non valido")
        limit = max(1, min(limit, MAX_OHLCV_LIMIT))

        df = await self._fetch_ohlcv(symbol, timeframe, limit)
        if df is None or df.empty:
            return web.json_response({"symbol": symbol, "timeframe": timeframe, "bars": []})

        bars = []
        for idx, row in df.iterrows():
            bars.append({
                "time": str(idx),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume", 0) or 0),
            })
        return web.json_response({
            "symbol": symbol,
            "timeframe": timeframe,
            "bars": bars,
        })

    # ── Handler: analisi ──────────────────────────────────────────────────

    async def analysis(self, request: web.Request) -> web.Response:
        symbol = request.query.get("symbol", "").strip()
        timeframe = request.query.get("timeframe", "1h").strip().lower()
        if not symbol:
            return error_response("Parametro symbol mancante")
        if timeframe not in VALID_TIMEFRAMES:
            return error_response(f"Timeframe non valido: {timeframe}")

        df = await self._fetch_ohlcv(symbol, timeframe, 300)
        if df is None or df.empty:
            return web.json_response({
                "symbol": symbol,
                "timeframe": timeframe,
                "regime": "unknown",
                "hurst": None,
                "dominant_period": None,
                "atr": None,
                "rsi": None,
                "macd": None,
                "fundamentals": None,
            })

        from indicators.cycle_analysis import DominantCycle, HurstExponent, MarketRegime
        from indicators.technical import TechnicalIndicators

        enriched = TechnicalIndicators.compute_all(df)
        last = enriched.iloc[-1]
        close = enriched["close"]

        hurst = HurstExponent.compute(close)
        cycle_period = DominantCycle.fft_period(close)
        regime = MarketRegime.detect(enriched, hurst, cycle_period)

        def _last(name: str) -> Optional[float]:
            try:
                value = last.get(name)
                if value is None:
                    return None
                value = float(value)
                return value if math.isfinite(value) else None
            except Exception:
                return None

        fundamentals = None
        try:
            from data.fundamental import fundamental_feed

            fund = await asyncio.wait_for(
                fundamental_feed.get_fundamentals(symbol, self._asset_type(symbol)),
                timeout=12,
            )
            if fund is not None:
                fundamentals = {
                    "pe_ratio": fund.pe_ratio,
                    "market_cap": fund.market_cap,
                    "dividend_yield": fund.dividend_yield,
                    "beta": fund.beta,
                    "roe": fund.roe,
                    "debt_equity": fund.debt_equity,
                    "profit_margin": fund.profit_margin,
                    "source": fund.source,
                }
        except Exception:
            fundamentals = None

        return web.json_response(json_safe({
            "symbol": symbol,
            "timeframe": timeframe,
            "regime": regime,
            "hurst": hurst,
            "dominant_period": cycle_period,
            "atr": _last("atr_14"),
            "rsi": _last("rsi_14"),
            "macd": _last("macd"),
            "macd_signal": _last("macd_signal"),
            "macd_hist": _last("macd_hist"),
            "adx": None,
            "last_close": _last("close"),
            "fundamentals": fundamentals,
        }))

    # ── Handler: pattern ──────────────────────────────────────────────────

    async def patterns(self, request: web.Request) -> web.Response:
        symbol = request.query.get("symbol", "").strip()
        timeframe = request.query.get("timeframe", "1h").strip().lower()
        if timeframe not in VALID_TIMEFRAMES:
            return error_response(f"Timeframe non valido: {timeframe}")

        from core.pattern_observer import get_pattern_observer
        from indicators.patterns import PatternDetector

        rows: List[Dict[str, Any]] = []
        observer = get_pattern_observer()

        if symbol:
            observations = await observer.get_all(symbol)
            for obs in observations:
                raw = obs.raw
                rows.append({
                    "id": obs.id,
                    "symbol": obs.symbol,
                    "pattern": raw.name,
                    "direction": raw.direction,
                    "status": obs.status,
                    "confidence": raw.confidence,
                    "timeframe": raw.timeframe,
                    "target_price": raw.target_price,
                    "confirmation_price": raw.confirmation_price,
                    "invalidation_price": raw.invalidation_price,
                    "forming_since": obs.forming_since,
                    "age_minutes": int(obs.age_seconds // 60),
                    "source": "observer",
                })

            df = await self._fetch_ohlcv(symbol, timeframe, 300)
            if df is not None and not df.empty:
                for raw in PatternDetector.detect_all(df, timeframe):
                    rows.append({
                        "id": f"detected-{raw.name}-{raw.detected_at.isoformat()}",
                        "symbol": symbol,
                        "pattern": raw.name,
                        "direction": raw.direction,
                        "status": "detected",
                        "confidence": raw.confidence,
                        "timeframe": raw.timeframe,
                        "target_price": raw.target_price,
                        "confirmation_price": raw.confirmation_price,
                        "invalidation_price": raw.invalidation_price,
                        "forming_since": raw.detected_at,
                        "age_minutes": 0,
                        "source": "detector",
                    })
        else:
            for obs in await observer.get_all():
                raw = obs.raw
                rows.append({
                    "id": obs.id,
                    "symbol": obs.symbol,
                    "pattern": raw.name,
                    "direction": raw.direction,
                    "status": obs.status,
                    "confidence": raw.confidence,
                    "timeframe": raw.timeframe,
                    "target_price": raw.target_price,
                    "confirmation_price": raw.confirmation_price,
                    "invalidation_price": raw.invalidation_price,
                    "forming_since": obs.forming_since,
                    "age_minutes": int(obs.age_seconds // 60),
                    "source": "observer",
                })

        return web.json_response({"patterns": json_safe(rows)})

    # ── Handler: backtest ─────────────────────────────────────────────────

    async def backtest(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return error_response("Body JSON non valido")
        if not isinstance(body, dict):
            return error_response("Body JSON non valido")

        symbol = str(body.get("symbol", "")).strip()
        strategy_name = str(body.get("strategy", "trend_following")).strip()
        timeframe = str(body.get("timeframe", "1h")).strip().lower()
        if not symbol:
            return error_response("Parametro symbol mancante")
        if strategy_name not in VALID_STRATEGIES:
            return error_response(f"Strategia non valida: {strategy_name}")
        if timeframe not in VALID_TIMEFRAMES:
            return error_response(f"Timeframe non valido: {timeframe}")
        try:
            capital = float(body.get("capital", 10000))
            days = int(body.get("days", 365))
        except (TypeError, ValueError):
            return error_response("capital o days non validi")
        if capital <= 0:
            return error_response("capital deve essere positivo")
        days = max(1, min(days, MAX_BACKTEST_DAYS))

        hours_per_bar = {
            "1m": 1 / 60, "5m": 1 / 12, "15m": 1 / 4, "30m": 1 / 2,
            "1h": 1, "4h": 4, "1d": 24, "1w": 168,
        }
        limit = max(300, int(days * 24 / hours_per_bar.get(timeframe, 1)))
        limit = min(limit, MAX_OHLCV_LIMIT)

        df = await self._fetch_ohlcv(symbol, timeframe, limit)
        if df is None or df.empty:
            return error_response(f"Nessun dato disponibile per {symbol} [{timeframe}]", 404)

        try:
            strategy = self._build_strategy(strategy_name, timeframe)
        except Exception as exc:
            return error_response(f"Strategia non disponibile: {exc}", 503)
        if strategy is None:
            return error_response(f"Strategia non valida: {strategy_name}")

        from backtesting.backtester import Backtester

        backtester = Backtester(initial_capital=capital)
        try:
            result = await asyncio.to_thread(
                backtester.run, df, strategy, symbol, None
            )
        except Exception as exc:
            return error_response(f"Backtest fallito: {exc}", 500)

        payload = result.to_dict()
        payload["equity_curve"] = result.equity_curve
        payload["trades"] = [
            {
                "symbol": t.symbol,
                "direction": t.direction,
                "entry_price": t.entry_price,
                "exit_price": t.exit_price,
                "quantity": t.quantity,
                "entry_time": t.entry_time,
                "exit_time": t.exit_time,
                "stop_loss": t.stop_loss,
                "take_profit": t.take_profit,
                "exit_reason": t.exit_reason,
                "strategy": t.strategy,
                "pnl": t.pnl,
                "pnl_pct": t.pnl_pct,
                "commission": t.commission,
                "bars_held": t.bars_held,
            }
            for t in result.trades
        ]
        return web.json_response(json_safe(payload))

    @staticmethod
    def _build_strategy(name: str, timeframe: str):
        from strategies.technical_strategy import (
            BreakoutStrategy,
            MeanReversionStrategy,
            ScalpingStrategy,
            TrendFollowingStrategy,
        )

        mapping = {
            "trend_following": TrendFollowingStrategy,
            "mean_reversion": MeanReversionStrategy,
            "breakout": BreakoutStrategy,
            "scalping": ScalpingStrategy,
        }
        if name == "ai_ensemble":
            from strategies.ai_strategy import AIStrategy

            return AIStrategy(timeframe=timeframe)
        cls = mapping.get(name)
        return cls(timeframe=timeframe) if cls else None

    # ── Handler: posizioni e ordini ───────────────────────────────────────

    async def positions(self, request: web.Request) -> web.Response:
        if self.engine is None:
            return web.json_response({"positions": []})

        try:
            broker_positions = await self.engine.broker.get_positions()
        except Exception:
            broker_positions = []

        engine_positions = self.engine._positions
        rows = []
        for pos in broker_positions:
            symbol = pos.get("symbol", "")
            meta = engine_positions.get(symbol, {})
            rows.append({
                "symbol": symbol,
                "display": meta.get("display", symbol),
                "direction": pos.get("direction", ""),
                "quantity": pos.get("quantity", 0),
                "entry_price": pos.get("avg_entry_price", meta.get("entry")),
                "current_price": pos.get("current_price"),
                "unrealized_pnl": pos.get("unrealized_pnl"),
                "pnl_pct": pos.get("unrealized_pnl_pct"),
                "market_value": pos.get("market_value"),
                "stop_loss": meta.get("sl"),
                "take_profit": meta.get("tp"),
                "strategy": meta.get("strategy", "manual"),
                "opened_at": meta.get("opened_at"),
            })
        return web.json_response({"positions": json_safe(rows)})

    async def create_order(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return error_response("Body JSON non valido")
        if not isinstance(body, dict):
            return error_response("Body JSON non valido")

        symbol = str(body.get("symbol", "")).strip()
        direction = str(body.get("direction", "")).strip().lower()
        try:
            quantity = float(body.get("quantity", 0))
            stop_loss = float(body.get("stop_loss", 0) or 0)
            take_profit = float(body.get("take_profit", 0) or 0)
        except (TypeError, ValueError):
            return error_response("quantity, stop_loss o take_profit non validi")

        if not symbol:
            return error_response("Parametro symbol mancante")
        if direction not in ("buy", "sell"):
            return error_response("direction deve essere buy o sell")
        if quantity <= 0:
            return error_response("quantity deve essere positivo")
        if stop_loss < 0 or take_profit < 0:
            return error_response("stop_loss e take_profit non possono essere negativi")
        if not self.engine_running:
            return error_response("Motore non attivo: avviare il motore prima di inviare ordini", 409)
        if self.engine is not None and self.engine.mode == "live" and not self.live_allowed():
            return error_response(
                "Modalità live non consentita su questa istanza web", 403
            )

        from core.signal_bus import OpenTradeCommand, get_bus

        await get_bus().send_command(OpenTradeCommand(
            symbol=symbol,
            direction=direction,
            quantity=quantity,
            stop_loss=stop_loss,
            take_profit=take_profit,
        ))
        self.record_event(
            "order",
            f"Ordine accettato: {direction.upper()} {quantity} {symbol}",
            symbol=symbol,
            direction=direction,
            quantity=quantity,
            stop_loss=stop_loss,
            take_profit=take_profit,
        )
        return web.json_response({"accepted": True, "symbol": symbol, "direction": direction})

    async def close_position(self, request: web.Request) -> web.Response:
        symbol = request.match_info.get("symbol", "").strip()
        return await self.close_position_symbol(symbol)

    async def close_position_symbol(self, symbol: str) -> web.Response:
        symbol = (symbol or "").strip()
        if not symbol:
            return error_response("Simbolo mancante")
        if not self.engine_running:
            return error_response("Motore non attivo", 409)

        from core.signal_bus import CloseTradeCommand, get_bus

        await get_bus().send_command(CloseTradeCommand(symbol=symbol))
        self.record_event("order", f"Chiusura posizione richiesta: {symbol}", symbol=symbol)
        return web.json_response({"accepted": True, "symbol": symbol})

    # ── Handler: engine ───────────────────────────────────────────────────

    async def engine_start(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            capital = float(body.get("capital", self.default_capital))
        except (TypeError, ValueError):
            return error_response("capital non valido")
        if capital <= 0:
            return error_response("capital deve essere positivo")
        mode = str(body.get("mode", self.default_mode)).strip().lower()
        if mode not in ("paper", "live"):
            return error_response("mode deve essere paper o live")
        if mode == "live" and not self.live_allowed():
            return error_response(
                "Modalità live disabilitata: impostare TRADINGIA_WEB_ALLOW_LIVE=1 "
                "per consentire ordini con denaro reale",
                403,
            )

        try:
            await self.start_engine(capital=capital, mode=mode)
        except Exception as exc:
            return error_response(f"Avvio motore fallito: {exc}", 500)
        return web.json_response({"started": True, "mode": mode, "capital": capital})

    async def engine_stop(self, request: web.Request) -> web.Response:
        await self.stop_engine()
        return web.json_response({"stopped": True})

    # ── Handler: eventi, impostazioni, allocazione ────────────────────────

    async def events(self, request: web.Request) -> web.Response:
        try:
            limit = int(request.query.get("limit", "100"))
        except ValueError:
            limit = 100
        limit = max(1, min(limit, MAX_EVENTS))
        return web.json_response({"events": list(self.event_log)[-limit:]})

    async def settings(self, request: web.Request) -> web.Response:
        from config.settings import settings

        return web.json_response({
            "app_name": settings.app_name,
            "version": settings.version,
            "environment": settings.env,
            "timezone": settings.timezone,
            "primary_timeframe": settings.primary_timeframe,
            "timeframes": settings.timeframes,
            "broker": settings.broker.active_broker,
            "risk": {
                "max_portfolio_risk_pct": settings.risk.max_portfolio_risk_pct,
                "max_drawdown_pct": settings.risk.max_drawdown_pct,
                "max_open_positions": settings.risk.max_open_positions,
                "max_position_size_pct": settings.risk.max_position_size_pct,
                "kelly_fraction": settings.risk.kelly_fraction,
                "use_trailing_stop": settings.risk.use_trailing_stop,
                "trailing_stop_pct": settings.risk.trailing_stop_pct,
            },
            "pattern": {
                "enabled": settings.pattern.enabled,
                "min_confidence": settings.pattern.min_confidence,
                "min_signal_confidence": settings.pattern.min_signal_confidence,
                "ttl_bars": settings.pattern.ttl_bars,
            },
            "ml": {
                "lookback_window": settings.ml.lookback_window,
                "min_confidence": settings.ml.min_confidence,
                "nightly_retrain_enabled": settings.ml.nightly_retrain_enabled,
            },
            "runtime": {
                "python": platform.python_version(),
                "platform": platform.system(),
                "engine_running": self.engine_running,
            },
        })

    async def allocation(self, request: web.Request) -> web.Response:
        now = time.monotonic()
        if (
            self._allocation_snapshot
            and now - self._allocation_updated_at < ALLOCATION_CACHE_SECONDS
        ):
            return web.json_response(self._allocation_snapshot)

        from data.feed import data_feed
        from portfolio.allocation_engine import TICKERS, AllocationEngine

        try:
            frames = await data_feed.get_multiple_ohlcv(TICKERS, "1d", 320)
        except Exception:
            frames = {}

        if not frames:
            return web.json_response({
                "weights": [],
                "exposure": None,
                "drawdown": None,
                "hwm": None,
                "realized_vol": None,
                "vix_regime": "unknown",
                "circuit_breaker": "unknown",
                "breaker_tripped": None,
            })

        import pandas as pd

        closes = {}
        for ticker in TICKERS:
            df = frames.get(ticker)
            if df is None or df.empty:
                continue
            closes[ticker] = df["close"].astype(float)
        if len(closes) < 2:
            return web.json_response({
                "weights": [],
                "exposure": None,
                "drawdown": None,
                "hwm": None,
                "realized_vol": None,
                "vix_regime": "unknown",
                "circuit_breaker": "unknown",
                "breaker_tripped": None,
            })

        prices = pd.DataFrame(closes).dropna()
        returns = prices.pct_change().dropna()

        if self._allocation_engine is None:
            self._allocation_engine = AllocationEngine()
        engine = self._allocation_engine
        engine.compute_target_weights(returns)
        step = engine.step(datetime.now(timezone.utc).date(), prices=prices.iloc[-1])

        weights = []
        for ticker in TICKERS:
            weights.append({
                "symbol": ticker,
                "target": float(engine.target_weights.get(ticker, 0.0)),
                "current": float(engine.current_weights.get(ticker, 0.0)),
            })

        snapshot = json_safe({
            "weights": weights,
            "exposure": step["exposure"],
            "vol_scaling": step["vol_scaling"],
            "cb_exposure": step["cb_exposure"],
            "drawdown": step["drawdown"],
            "hwm": step["hwm"],
            "realized_vol": step["realized_vol"],
            "vix_regime": step["vix_regime"],
            "circuit_breaker": "tripped" if step["cb_exposure"] < 0.99 else "normal",
            "breaker_tripped": step["cb_exposure"] < 0.99,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        self._allocation_snapshot = snapshot
        self._allocation_updated_at = now
        return web.json_response(snapshot)

    # ── Static frontend ───────────────────────────────────────────────────

    async def index(self, request: web.Request) -> web.StreamResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return error_response("Frontend non trovato", 404)
        return web.FileResponse(index_file, headers={"Cache-Control": "no-store"})

    async def asset(self, request: web.Request) -> web.StreamResponse:
        """Serve un file statico per nome (usato dal fallback SPA)."""
        name = request.match_info.get("name") or request.match_info.get("tail")
        if not name:
            name = strip_preview_prefix(request.path).lstrip("/")
        if not name or "/" in name or ".." in name:
            return error_response("Asset non valido", 404)
        target = STATIC_DIR / name
        if not target.exists() or not target.is_file():
            return error_response("Asset non trovato", 404)
        return web.FileResponse(target, headers={"Cache-Control": "no-store"})

    async def spa_fallback(self, request: web.Request) -> web.StreamResponse:
        """Fallback SPA: dispatch manuale per path con prefisso (es. /preview/<id>/).

        Il reverse proxy dell'anteprima inoltra il path completo, quindi qui
        il prefisso viene rimosso e la richiesta viene instradata come se
        arrivasse alla root dell'app.
        """
        app_path = strip_preview_prefix(request.path)
        tail = app_path.lstrip("/")

        if app_path.startswith("/api/"):
            return await self.dispatch_api(request, app_path)

        if tail.endswith((".css", ".js")):
            return await self.serve_asset_name(tail)

        return await self.index(request)

    async def prefixed_asset(self, request: web.Request) -> web.StreamResponse:
        """Serve gli asset richiesti con prefisso di anteprima."""
        app_path = strip_preview_prefix(request.path)
        return await self.serve_asset_name(app_path.lstrip("/"))

    async def dispatch_api(self, request: web.Request, app_path: str) -> web.StreamResponse:
        """Instrada una richiesta API quando il path porta un prefisso."""
        method = request.method.upper()
        route = app_path[len("/api/"):].strip("/")

        if method == "GET":
            handlers = {
                "health": self.health,
                "status": self.status,
                "instruments": self.instruments,
                "quotes": self.quotes,
                "ohlcv": self.ohlcv,
                "analysis": self.analysis,
                "patterns": self.patterns,
                "positions": self.positions,
                "events": self.events,
                "settings": self.settings,
                "allocation": self.allocation,
            }
            handler = handlers.get(route)
            if handler is not None:
                return await handler(request)

        if method == "POST":
            handlers = {
                "backtest": self.backtest,
                "orders": self.create_order,
                "engine/start": self.engine_start,
                "engine/stop": self.engine_stop,
            }
            handler = handlers.get(route)
            if handler is not None:
                return await handler(request)

        if method == "DELETE" and route.startswith("positions/"):
            symbol = route[len("positions/"):]
            return await self.close_position_symbol(symbol)

        return error_response("Endpoint API non trovato", 404)

    async def serve_asset_name(self, name: str) -> web.StreamResponse:
        """Serve un asset statico indicato dal nome (senza slash)."""
        if not name or "/" in name or ".." in name:
            return error_response("Asset non valido", 404)
        target = STATIC_DIR / name
        if not target.exists() or not target.is_file():
            return error_response("Asset non trovato", 404)
        return web.FileResponse(target, headers={"Cache-Control": "no-store"})

    async def root_asset(self, request: web.Request) -> web.StreamResponse:
        """Serve gli asset richiesti dalla root (app.js, styles.css)."""
        return await self.asset(request)

    @web.middleware
    async def security_headers(self, request: web.Request, handler):
        response = await handler(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response


APP_STATE_KEY = web.AppKey("tradingia_state", TradingWebApp)


def create_app(
    default_capital: float = 1000.0,
    default_mode: str = "paper",
) -> web.Application:
    state = TradingWebApp(
        default_capital=default_capital,
        default_mode=default_mode,
    )
    app = web.Application(middlewares=[state.security_headers])
    app[APP_STATE_KEY] = state

    app.router.add_get("/api/health", state.health)
    app.router.add_get("/api/status", state.status)
    app.router.add_get("/api/instruments", state.instruments)
    app.router.add_get("/api/quotes", state.quotes)
    app.router.add_get("/api/ohlcv", state.ohlcv)
    app.router.add_get("/api/analysis", state.analysis)
    app.router.add_get("/api/patterns", state.patterns)
    app.router.add_post("/api/backtest", state.backtest)
    app.router.add_get("/api/positions", state.positions)
    app.router.add_post("/api/orders", state.create_order)
    app.router.add_delete("/api/positions/{symbol}", state.close_position)
    app.router.add_post("/api/engine/start", state.engine_start)
    app.router.add_post("/api/engine/stop", state.engine_stop)
    app.router.add_get("/api/events", state.events)
    app.router.add_get("/api/settings", state.settings)
    app.router.add_get("/api/allocation", state.allocation)

    if STATIC_DIR.exists():
        app.router.add_static("/static/", path=str(STATIC_DIR), show_index=False)
    app.router.add_get("/", state.index)
    app.router.add_get("/index.html", state.index)
    app.router.add_get("/app.js", state.root_asset)
    app.router.add_get("/styles.css", state.root_asset)
    app.router.add_get("/preview/{preview_id}/app.js", state.prefixed_asset)
    app.router.add_get("/preview/{preview_id}/styles.css", state.prefixed_asset)
    app.router.add_get("/{tail:.*}", state.spa_fallback)

    app.on_startup.append(state.on_startup)
    app.on_cleanup.append(state.on_cleanup)
    return app


def main(
    host: Optional[str] = None,
    port: Optional[int] = None,
    capital: Optional[float] = None,
    mode: Optional[str] = None,
) -> None:
    parser = argparse.ArgumentParser(description="TradingIA web server")
    parser.add_argument("--host", default=os.getenv("DASHBOARD_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.getenv("DASHBOARD_PORT", DEFAULT_PORT)))
    parser.add_argument("--capital", type=float, default=1000.0)
    parser.add_argument("--mode", choices=("paper", "live"), default="paper")
    args = parser.parse_args()

    bind_host = host or args.host
    bind_port = int(port or args.port)
    initial_capital = capital if capital is not None else args.capital
    initial_mode = mode if mode is not None else args.mode

    app = create_app(default_capital=initial_capital, default_mode=initial_mode)
    print(f"TradingIA Web → http://{bind_host}:{bind_port}", flush=True)
    web.run_app(app, host=bind_host, port=bind_port, print=None)


if __name__ == "__main__":
    main()
