# Archivio della memoria del progetto (SDMP Code)

Le voci per esteso, nello stesso formato di `.sdmp/MEMORY.md` (`- **chiave**: valore`). In `.sdmp/MEMORY.md` sta solo l'indice,
una riga per voce: qui si legge la voce intera quando l'indice non basta (`read_file`). Modificabile a mano.

- **engine-adapter-flag**: Fase 1 consolidamento engine (docs/ENGINE_CONSOLIDATION.md): `core/engine_interface.py` (ABC AbstractEngine), `core/engine_adapter.py` (EngineAdapter, delega pura + dedupe EngineStatusEvent), `core/allocation_runner.py` (hook lazy a portfolio.allocation_engine, degrado sicuro). Flag env ENGINE_USE_ADAPTER (default 0 = status quo, paper trading vivo invariato) e ENGINE_ALLOCATION (default segue adapter). Orchestrator accetta `engine: AbstractEngine` opzionale; se già AbstractEngine non viene doppio-wrappato. Test: `python -m pytest core/test_engine_interface.py` (offline, usa FakeEngine su PaperBroker).
