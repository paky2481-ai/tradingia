"""
[Paky] AllocationEngineRunner — Hook leggero al motore di allocazione

Vedi docs/ENGINE_CONSOLIDATION.md (integrazione Fase 1, flag-gated).
`portfolio/allocation_engine.py` è sviluppato IN PARALLELO: questo runner
lo importa LAZIAMENTE e traduce i target in ordini paper tramite il broker
dell'engine. Se l'import fallisce (modulo non ancora pronto) degrada con
log chiaro e continua col comportamento attuale: nessun ordine, nessun errore.

Contratto accettato per i target (defensivo, modulo sviluppato in parallelo):
    {"SPY": 0.25, ...}                    pesi frazione equity (0 < v <= 1.5)
    {"SPY": 120, ...}                     quantità assolute (v > 1.5)
    dict risultato di AllocationEngine.step() → usa "executed_weights"

Uso (solo con ENGINE_USE_ADAPTER=1):
    runner = adapter.get_allocation_runner()
    executed = await runner.rebalance({"EURUSD=X": 0.25, "AAPL": 120})
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from core.signal_bus import get_bus, TradeOpenedEvent
from utils.logger import get_logger

logger = get_logger.bind(name="allocation_runner")

# Soglia per distinguere peso (frazione di equity) da quantità assoluta
_WEIGHT_THRESHOLD = 1.5


class AllocationEngineRunner:
    """Esegue il rebalance paper dai target di AllocationEngine."""

    def __init__(self, adapter=None, broker=None):
        self.adapter = adapter
        self.broker = broker
        self._bus = get_bus()
        self._engine_cls = None        # cache classe lazy
        self._allocation = None        # cache istanza
        self._unavailable = False      # degrado permanente dopo errore d'import

    # ── Lazy import del modulo parallelo ──────────────────────────────────

    def _get_allocation(self):
        """Import lazy di AllocationEngine. None + log se non ancora pronto."""
        if self._unavailable:
            return None
        if self._allocation is not None:
            return self._allocation
        try:
            from portfolio.allocation_engine import AllocationEngine
        except ImportError as e:
            logger.info(
                f"[allocation] portfolio.allocation_engine non ancora disponibile "
                f"({e}) — continuo col comportamento attuale"
            )
            self._unavailable = True
            return None
        except Exception as e:
            logger.warning(
                f"[allocation] Errore importando portfolio.allocation_engine: {e} "
                f"— continuo col comportamento attuale"
            )
            self._unavailable = True
            return None
        try:
            self._allocation = AllocationEngine()
        except TypeError as e:
            logger.warning(
                f"[allocation] Firma AllocationEngine inattesa ({e}) — degrado"
            )
            self._unavailable = True
            return None
        except Exception as e:
            logger.warning(
                f"[allocation] Impossibile istanziare AllocationEngine: {e} — degrado"
            )
            self._unavailable = True
            return None
        logger.info("[allocation] AllocationEngine collegato via runner (paper)")
        return self._allocation

    # ── Rebalance ─────────────────────────────────────────────────────────

    async def rebalance(self, targets: Optional[Dict[str, float]]) -> int:
        """
        Traduce i target in ordini paper sul broker dell'engine.
        Ritorna il numero di ordini eseguiti con successo.
        Qualsiasi errore del modulo di allocazione degrada a 0 (mai alzare).
        """
        if not targets:
            return 0
        targets = self._normalize_targets(targets)
        if not targets:
            return 0
        alloc = self._get_allocation()
        if alloc is None:
            return 0

        executed = 0
        try:
            equity = await self._current_equity()
        except Exception as e:
            logger.warning(f"[allocation] Equity non disponibile: {e} — skip rebalance")
            return 0

        for symbol, value in dict(targets).items():
            try:
                quantity = self._to_quantity(symbol, float(value), equity)
                if quantity <= 0:
                    continue
                direction = "buy"
                if await self._would_reduce(symbol, quantity):
                    direction = "sell"
                result = await self.broker.place_order(
                    symbol=symbol, direction=direction,
                    quantity=quantity, order_type="market",
                )
                if not getattr(result, "success", False):
                    logger.warning(
                        f"[allocation] Ordine paper rifiutato: {symbol} "
                        f"{direction} {quantity} — "
                        f"{getattr(result, 'message', 'no message')}"
                    )
                    continue
                executed += 1
                self._emit_opened(symbol, direction, quantity,
                                  getattr(result, "price", None))
                logger.info(
                    f"[allocation] PAPER ORDER | {direction.upper()} {quantity} "
                    f"{symbol} @ {getattr(result, 'price', '?')}"
                )
            except Exception as e:
                logger.warning(f"[allocation] Errore su {symbol}: {e} — skip")
        return executed

    # ── Helper ────────────────────────────────────────────────────────────

    def _normalize_targets(self, targets) -> Dict[str, float]:
        """Accetta anche il dict restituito da AllocationEngine.step()."""
        if isinstance(targets, dict) and "executed_weights" in targets:
            try:
                targets = dict(targets["executed_weights"])
            except Exception as e:
                logger.warning(f"[allocation] executed_weights illeggibile: {e}")
                return {}
        return dict(targets or {})

    def _to_quantity(self, symbol: str, value: float, equity: float) -> float:
        """Target peso→quantità (serve un prezzo noto) oppure quantità diretta."""
        if value > _WEIGHT_THRESHOLD:
            return round(value, 8)
        price = self._price_of(symbol)
        if price is None or price <= 0 or equity <= 0:
            logger.warning(
                f"[allocation] Prezzo mancante per {symbol}: "
                f"target peso {value} non traducibile — skip"
            )
            return 0.0
        return round((value * equity) / price, 8)

    def _price_of(self, symbol: str) -> Optional[float]:
        price_feed = getattr(self.broker, "_price_feed", None)
        if isinstance(price_feed, dict):
            p = price_feed.get(symbol)
            if p:
                return float(p)
        return None

    async def _current_equity(self) -> float:
        if self.adapter is not None:
            return float(await self.adapter.get_equity())
        account = await self.broker.get_account()
        return float(account.equity)

    async def _would_reduce(self, symbol: str, quantity: float) -> bool:
        """True se un 'sell' riduce/chiude una posizione long esistente."""
        try:
            positions = await self.broker.get_positions()
        except Exception:
            return False
        for pos in positions or []:
            if pos.get("symbol") == symbol and pos.get("direction") == "buy":
                return float(quantity) >= float(pos.get("quantity", 0)) * 0.5
        return False

    def _emit_opened(self, symbol: str, direction: str, quantity: float, price):
        """Rende l'ordine allocation visibile in GUI (bus), come i trade engine."""
        if self.adapter is None or price is None:
            return
        try:
            self.adapter.emit_trade_opened(TradeOpenedEvent(
                symbol=symbol, display=symbol,
                direction=direction, quantity=quantity,
                entry_price=float(price), stop_loss=0.0, take_profit=0.0,
                strategy="allocation", risk_eur=0.0,
            ))
        except Exception as e:
            logger.debug(f"[allocation] Emit trade_opened fallito: {e}")
