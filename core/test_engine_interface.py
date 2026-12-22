"""
Test Fase 1 — Contratto Engine (docs/ENGINE_CONSOLIDATION.md)

Offline: nessuna rete. Usano un FakeEngine (AbstractEngine su PaperBroker)
per verificare l'adapter con flag OFF e ON, il dedupe degli EngineStatusEvent
e il degrado sicuro dell'AllocationEngineRunner.

Run: python -m pytest core/test_engine_interface.py -v
"""

import asyncio
import os

import pytest

from brokers.paper_broker import PaperBroker
from core.engine_interface import AbstractEngine, adapter_enabled, allocation_enabled
from core.engine_adapter import EngineAdapter
from core.allocation_runner import AllocationEngineRunner
from core.signal_bus import EngineStatusEvent


# ─────────────────────────────────────────────────────────────────────────────
# Fake engine: contratto completo su PaperBroker, senza loop e senza rete
# ─────────────────────────────────────────────────────────────────────────────

class FakeEngine(AbstractEngine):
    def __init__(self):
        self.broker = PaperBroker(initial_capital=10_000.0, commission_pct=0.0)
        self._running = False
        self.started = 0
        self.stopped = 0

    async def start(self):
        self.started += 1
        self._running = True

    async def stop(self):
        self.stopped += 1
        self._running = False

    def is_running(self) -> bool:
        return self._running

    async def get_equity(self) -> float:
        account = await self.broker.get_account()
        return float(account.equity)

    async def get_positions(self):
        return await self.broker.get_positions()

    def get_daily_pnl(self) -> float:
        return -12.5


@pytest.fixture
def fake_engine():
    return FakeEngine()


# ─────────────────────────────────────────────────────────────────────────────
# Flag
# ─────────────────────────────────────────────────────────────────────────────

def test_flags_default_off(monkeypatch):
    for var in ("ENGINE_USE_ADAPTER", "ENGINE_ALLOCATION"):
        monkeypatch.delenv(var, raising=False)
    assert adapter_enabled() is False
    assert allocation_enabled() is False


def test_flags_parse(monkeypatch):
    monkeypatch.setenv("ENGINE_USE_ADAPTER", "1")
    assert adapter_enabled() is True
    assert allocation_enabled() is True
    monkeypatch.setenv("ENGINE_USE_ADAPTER", "true")
    monkeypatch.setenv("ENGINE_ALLOCATION", "0")
    assert adapter_enabled() is True
    assert allocation_enabled() is False
    monkeypatch.setenv("ENGINE_USE_ADAPTER", "0")
    monkeypatch.delenv("ENGINE_ALLOCATION")
    assert adapter_enabled() is False


# ─────────────────────────────────────────────────────────────────────────────
# Contratto: TradingEngine implementa l'ABC (aggiunte retrocompatibili)
# ─────────────────────────────────────────────────────────────────────────────

def test_trading_engine_implements_abstract_engine():
    from core.engine import TradingEngine
    assert issubclass(TradingEngine, AbstractEngine)
    engine = TradingEngine(capital=1000.0, mode="paper")
    assert isinstance(engine, AbstractEngine)
    assert engine.is_running() is False
    assert engine.get_daily_pnl() == 0.0
    assert asyncio.run(engine.get_equity()) == pytest.approx(1000.0)
    assert asyncio.run(engine.get_positions()) == []


def test_abstract_engine_cannot_be_instantiated():
    with pytest.raises(TypeError):
        AbstractEngine()


# ─────────────────────────────────────────────────────────────────────────────
# Adapter: flag OFF → comportamento invariato (solo delega)
# ─────────────────────────────────────────────────────────────────────────────

def test_adapter_flag_off_no_allocation(monkeypatch, fake_engine):
    monkeypatch.delenv("ENGINE_USE_ADAPTER", raising=False)
    adapter = EngineAdapter(fake_engine)
    assert adapter.get_allocation_runner() is None
    assert asyncio.run(adapter.rebalance({"AAPL": 0.5})) == 0


def test_adapter_delegates_contract(fake_engine):
    adapter = EngineAdapter(fake_engine)
    assert adapter.is_running() is False
    asyncio.run(adapter.start())
    assert fake_engine.started == 1
    assert adapter.is_running() is True
    asyncio.run(adapter.stop())
    assert fake_engine.stopped == 1
    assert adapter.is_running() is False
    assert adapter.get_daily_pnl() == pytest.approx(-12.5)
    assert asyncio.run(adapter.get_equity()) == pytest.approx(10_000.0)
    assert asyncio.run(adapter.get_positions()) == []


def test_adapter_rejects_non_abstract_engine():
    with pytest.raises(TypeError):
        EngineAdapter(object())


# ─────────────────────────────────────────────────────────────────────────────
# Adapter: dedupe EngineStatusEvent (punto 3 del documento — eventi doppi)
# ─────────────────────────────────────────────────────────────────────────────

def _status(equity=10_000.0):
    return EngineStatusEvent(
        running=True, mode="paper", equity=equity, daily_pnl=0.0,
        drawdown_pct=0.0, open_positions=0, total_return_pct=0.0,
        last_scan="00:00:00",
    )


def test_adapter_dedupes_identical_status(fake_engine):
    adapter = EngineAdapter(fake_engine)
    assert adapter.emit_engine_status(_status()) is True
    assert adapter.emit_engine_status(_status()) is False       # doppio soppresso
    assert adapter.emit_engine_status(_status(equity=10_100.0)) is True  # cambia → passa


def test_adapter_status_after_dedup_window(fake_engine, monkeypatch):
    adapter = EngineAdapter(fake_engine)
    adapter.STATUS_DEDUP_WINDOW = 0.0
    assert adapter.emit_engine_status(_status()) is True
    assert adapter.emit_engine_status(_status()) is True        # finestra 0 → non dedup


# ─────────────────────────────────────────────────────────────────────────────
# AllocationEngineRunner: import lazy + degrado sicuro (modulo non pronto)
# ─────────────────────────────────────────────────────────────────────────────

def test_allocation_runner_missing_price_skips_safely(fake_engine):
    """Il modulo esiste già (agente parallelo): senza prezzi → 0 ordini, no raise."""
    runner = AllocationEngineRunner(adapter=EngineAdapter(fake_engine),
                                    broker=fake_engine.broker)
    assert asyncio.run(runner.rebalance({"AAPL": 0.5})) == 0
    assert runner._unavailable is False


def test_allocation_runner_weight_to_paper_order(fake_engine):
    broker = fake_engine.broker
    broker.set_price("SPY", 400.0)   # 0.25 × €10.000 / 400 = 6.25 azioni
    runner = AllocationEngineRunner(adapter=EngineAdapter(fake_engine), broker=broker)
    assert asyncio.run(runner.rebalance({"SPY": 0.25})) == 1
    positions = asyncio.run(broker.get_positions())
    assert len(positions) == 1
    assert positions[0]["symbol"] == "SPY"
    assert positions[0]["quantity"] == pytest.approx(6.25)


def test_allocation_runner_step_dict(fake_engine):
    """Accetta il dict risultato di AllocationEngine.step() (executed_weights)."""
    broker = fake_engine.broker
    broker.set_price("SPY", 400.0)
    runner = AllocationEngineRunner(adapter=EngineAdapter(fake_engine), broker=broker)
    step_result = {"executed_weights": {"SPY": 0.10}, "exposure": 0.8}
    assert asyncio.run(runner.rebalance(step_result)) == 1
    positions = asyncio.run(broker.get_positions())
    assert positions[0]["quantity"] == pytest.approx(0.10 * 10_000.0 / 400.0)


def test_allocation_runner_empty_targets(fake_engine):
    runner = AllocationEngineRunner(adapter=EngineAdapter(fake_engine),
                                    broker=fake_engine.broker)
    assert asyncio.run(runner.rebalance(None)) == 0
    assert asyncio.run(runner.rebalance({})) == 0


def test_adapter_rebalance_flag_on_degrades(monkeypatch, fake_engine):
    monkeypatch.setenv("ENGINE_USE_ADAPTER", "1")
    adapter = EngineAdapter(fake_engine)
    # Import fallisce (modulo in parallelo non ancora presente) → 0 ordini, no raise
    assert asyncio.run(adapter.rebalance({"AAPL": 0.5})) == 0


# ─────────────────────────────────────────────────────────────────────────────
# Orchestrator: flag OFF → nessun engine (status quo); flag ON → contratto
# ─────────────────────────────────────────────────────────────────────────────

def test_orchestrator_flag_off_has_no_engine(monkeypatch):
    monkeypatch.delenv("ENGINE_USE_ADAPTER", raising=False)
    from core.orchestrator import TradingOrchestrator
    orch = TradingOrchestrator()
    assert orch.engine is None


def test_orchestrator_flag_on_uses_engine_contract(monkeypatch, fake_engine):
    monkeypatch.setenv("ENGINE_USE_ADAPTER", "1")
    from core.orchestrator import TradingOrchestrator
    orch = TradingOrchestrator(engine=fake_engine)
    # FakeEngine è già un AbstractEngine: nessun doppio wrapper, contratto ok
    assert orch.engine is fake_engine
    assert orch.engine.is_running() is False
    assert asyncio.run(orch.engine.get_equity()) == pytest.approx(10_000.0)


def test_orchestrator_accepts_explicit_engine_flag_off(monkeypatch, fake_engine):
    monkeypatch.delenv("ENGINE_USE_ADAPTER", raising=False)
    from core.orchestrator import TradingOrchestrator
    orch = TradingOrchestrator(engine=fake_engine)
    # Engine esplicito viene sempre rispettato, anche col flag OFF
    assert orch.engine is fake_engine
