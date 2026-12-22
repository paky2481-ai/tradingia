# Backtest E3 — Motore di allocazione disciplinato

Periodo: 2007-01-04 → 2026-12-21 (19.9 anni). Dati: yfinance, prezzi aggiustati.
Costo modellato: 15 bps per unità di turnover one-way.

## Risultati complessivi (netti dei costi)

| Metrica | Motore | SPY buy&hold |
|---|---|---|
| CAGR | 4.54% | 10.59% |
| Vol realizzata | 6.60% | 19.59% |
| Sharpe | 0.70 | 0.61 |
| Max drawdown | -18.56% | -55.19% |

- Vol realizzata media del motore: 6.00% (target 12%)
- Turnover medio: 0.33x/anno
- Costo medio: 0.05%/anno
- Esposizione media: 91.73%

## Regimi di mercato

| Regime | Motore | SPY | MaxDD motore |
|---|---|---|---|
| GFC 2008 | -2.88% | -54.77% | -18.56% |
| Covid 2020 | -10.12% | -33.40% | -13.83% |
| 2022 bear | -14.71% | -24.06% | -14.41% |

## Note oneste

- Numeri prodotti dal run reale (`python scripts/backtest_engine.py`), non interpretati.
- La vol realizzata media resta sotto il target 12%: con scaling vincolato a [0,1] (nessuna leva) il motore non può aumentare l'esposizione quando la vol ERC è bassa.
- L'esposizione unlevered e il circuit breaker riducono il rendimento nei bull market: il confronto con SPY va letto alla luce dei limiti dichiarati in §9 del design.
- Equity curve: `scripts/engine_backtest_equity.csv`.
