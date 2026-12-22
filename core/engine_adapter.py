"""
[Paky] EngineAdapter — Thin wrapper verso il contratto AbstractEngine (Fase 1)

Vedi docs/ENGINE_CONSOLIDATION.md. NON sposta nessuna logica:
  - wrappa un `AbstractEngine` (default: TradingEngine) e delega tutto;
  - centralizza l'emissione `engine_status` con dedupe, per evitare eventi
    doppi verso la GUI quando Engine e Orchestrator emettono entrambi
    (punto 3 del documento). Con flag OFF l'adapter non è interposto e
    il paper trading vivo si comporta esattamente come oggi.

Attivazione (default OFF):
    ENGINE_USE_ADAPTER=1
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from core.engine_interface import AbstractEngine, adapter_enabled
from core.signal_bus import (
    get_bus,
    EngineStatusEvent,
    TradeOpenedEvent,
)
from utils.logger import get_logger

logger = get_logger.bind(name="engine_adapter")


class EngineAdapter(AbstractEngine):
    """
    Espone il contratto AbstractEngine verso l'Orchestrator delegando
    all'engine concreto. Aggiunge solo:
      - dedupe degli EngineStatusEvent identici ravvicinati (eventi doppi);
      - hook facoltativo al motore di allocazione (AllocationEngineRunner).
    """

    #: finestra (secondi) entro cui uno status identico viene considerato doppio
    STATUS_DEDUP_WINDOW = 1.0

    def __init__(self, engine: AbstractEngine = None):
        if engine is None:
            # Import lazy: evita cicli e non pesa sui percorsi che non usano l'adapter
            from core.engine import TradingEngine
            engine = TradingEngine()
        if not isinstance(engine, AbstractEngine):
            raise TypeError(
                f"EngineAdapter richiede un AbstractEngine, ricevuto {type(engine).__name__}"
            )
        self.engine = engine
        self._bus = get_bus()
        self._last_status_key: Optional[tuple] = None
        self._last_status_ts: float = 0.0
        self._allocation_runner = None

    # ── Contratto: delega pura ────────────────────────────────────────────

    async def start(self):
        await self.engine.start()

    async def stop(self):
        await self.engine.stop()

    def is_running(self) -> bool:
        return self.engine.is_running()

    async def get_equity(self) -> float:
        return await self.engine.get_equity()

    async def get_positions(self) -> List[Dict[str, Any]]:
        return await self.engine.get_positions()

    def get_daily_pnl(self) -> float:
        return self.engine.get_daily_pnl()

    # ── Emissione SignalBus centralizzata ─────────────────────────────────

    def emit_engine_status(self, event: EngineStatusEvent) -> bool:
        """
        Emette l'EngineStatusEvent solo se diverso dall'ultimo emesso
        nella finestra STATUS_DEDUP_WINDOW. Ritorna True se emesso.
        """
        key = (
            bool(event.running), str(event.mode),
            round(float(event.equity), 6), round(float(event.daily_pnl), 6),
            round(float(event.drawdown_pct), 6), int(event.open_positions),
        )
        now = time.monotonic()
        if (
            key == self._last_status_key
            and (now - self._last_status_ts) < self.STATUS_DEDUP_WINDOW
        ):
            logger.debug("EngineStatusEvent duplicato soppresso (adapter)")
            return False
        self._last_status_key = key
        self._last_status_ts = now
        self._bus.emit_engine_status(event)
        return True

    def emit_log(self, message: str, color: str = "#8b949e"):
        self._bus.emit_log(message, color)

    def emit_trade_opened(self, event: TradeOpenedEvent):
        self._bus.emit_trade_opened(event)

    # ── Hook motore di allocazione ────────────────────────────────────────

    def get_allocation_runner(self):
        """
        Ritorna (creandolo al primo uso) l'AllocationEngineRunner collegato
        a questo adapter. Ritorna None se il flag non è attivo.
        """
        if not adapter_enabled():
            return None
        if self._allocation_runner is None:
            from core.allocation_runner import AllocationEngineRunner
            broker = getattr(self.engine, "broker", None)
            self._allocation_runner = AllocationEngineRunner(
                adapter=self, broker=broker,
            )
        return self._allocation_runner

    async def rebalance(self, targets: Dict[str, float]) -> int:
        """
        Traduce i target del motore di allocazione in ordini paper.
        Ritorna il numero di ordini eseguiti; degrada a 0 con log chiaro
        se AllocationEngine/runner non sono disponibili.
        """
        runner = self.get_allocation_runner()
        if runner is None:
            logger.info("Allocation hook disattivato (ENGINE_USE_ADAPTER=0)")
            return 0
        return await runner.rebalance(targets)
