# Archivio della memoria del progetto (SDMP Code)

Le voci per esteso, nello stesso formato di `.sdmp/MEMORY.md` (`- **chiave**: valore`). In `.sdmp/MEMORY.md` sta solo l'indice,
una riga per voce: qui si legge la voce intera quando l'indice non basta (`read_file`). Modificabile a mano.

- **engine-adapter-flag**: Fase 1 consolidamento engine MERGIATA in main (PR #15, commit 9a6f331, 2026-12-21): core/engine_interface.py (ABC AbstractEngine), engine_adapter.py + allocation_runner.py dietro flag ENGINE_USE_ADAPTER/ENGINE_ALLOCATION default OFF (paper trading vivo invariato); portfolio/allocation_engine.py (ERC, Ledoit-Wolf T=252, vol target 12% unlevered, circuit breaker 8%/15%, ribilancio mensile+5%, crisis VIX>40); backtest 2007-2026 su yfinance: Sharpe 0,70, MaxDD -18,6% (docs/ENGINE_BACKTEST_RESULTS.md); GUI workspace "Allocazione" (Ctrl+7). Prossimo passo: provare GUI e sessione paper con adapter attivo su macchina reale (il container non ha libEGL).
