"""
[Paky] Engine Interface — Contratto esplicito Engine ↔ Orchestrator (Fase 1)

Vedi docs/ENGINE_CONSOLIDATION.md. Questo modulo NON contiene logica di
trading: definisce solo il contratto ABC che TradingEngine implementa
retrocompatibilmente e che EngineAdapter espone verso l'Orchestrator.

Nota sui tipi: il paper trading vivo usa dict (PaperBroker.get_positions),
quindi `get_positions` ritorna List[dict] — non spostiamo logica in Fase 1.

Flag di attivazione (default OFF — comportamento attuale invariato):
    ENGINE_USE_ADAPTER=1  →  Orchestrator interpose l'EngineAdapter
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any, Dict, List


# Valori considerati "attivi" per i flag engine via env (insensibili a maiuscole)
_TRUTHY = {"1", "true", "yes", "on"}


def adapter_enabled(env: Dict[str, str] = None) -> bool:
    """True se ENGINE_USE_ADAPTER è attivo. Default: False (status quo)."""
    raw = (env or os.environ).get("ENGINE_USE_ADAPTER", "")
    return str(raw).strip().lower() in _TRUTHY


def allocation_enabled(env: Dict[str, str] = None) -> bool:
    """Hook motore di allocazione: attivo se ENGINE_ALLOCATION è settato,
    altrimenti segue ENGINE_USE_ADAPTER."""
    env = env or os.environ
    raw = env.get("ENGINE_ALLOCATION")
    if raw is not None and str(raw).strip() != "":
        return str(raw).strip().lower() in _TRUTHY
    return adapter_enabled(env)


class AbstractEngine(ABC):
    """
    Contratto minimo che l'Orchestrator (e in Fase 2 la GUI) usa per
    parlare con un engine di trading, senza conoscere la classe concreta.
    """

    @abstractmethod
    async def start(self):
        """Avvia l'engine (loop completo)."""

    @abstractmethod
    async def stop(self):
        """Ferma l'engine in modo pulito."""

    @abstractmethod
    def is_running(self) -> bool:
        """Stato del loop operativo."""

    @abstractmethod
    async def get_equity(self) -> float:
        """Equity corrente (async: può richiedere I/O al broker)."""

    @abstractmethod
    async def get_positions(self) -> List[Dict[str, Any]]:
        """Posizioni aperte (dict compatibili con BaseBroker.get_positions)."""

    @abstractmethod
    def get_daily_pnl(self) -> float:
        """P&L giornaliero (stato interno, sincrono)."""
