"""Backtest E3 — motore di allocazione disciplinato (docs/EXECUTION_ENGINE_DESIGN.md).

Universo 8 ETF dal 2006, ERC Ledoit-Wolf T=252 ricalcolo settimanale,
vol target 12% unlevered, circuit breaker, costi modellati.
Output: docs/ENGINE_BACKTEST_RESULTS.md + scripts/engine_backtest_equity.csv.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from portfolio.allocation_engine import TICKERS, COV_WINDOW, AllocationEngine

START = "2006-01-01"
COST_PER_TURNOVER = 0.0015  # 15 bps per unità di turnover one-way

REGIMI = {
    "GFC 2008": ("2007-10-09", "2009-03-09"),
    "Covid 2020": ("2020-02-19", "2020-03-23"),
    "2022 bear": ("2022-01-03", "2022-10-12"),
}


def download_prices() -> tuple[pd.DataFrame, pd.Series]:
    import yfinance as yf

    data = yf.download(TICKERS + ["^VIX"], start=START, progress=False, auto_adjust=True)
    close = data["Close"][TICKERS].dropna(how="all")
    vix = data["Close"]["^VIX"].reindex(close.index).ffill()
    return close, vix


def metrics(returns: pd.Series) -> dict:
    rets = returns.dropna()
    years = len(rets) / 252
    equity = (1 + rets).cumprod()
    cagr = equity.iloc[-1] ** (1 / years) - 1
    vol = rets.std() * np.sqrt(252)
    sharpe = rets.mean() / rets.std() * np.sqrt(252) if rets.std() > 0 else 0.0
    dd = (equity / equity.cummax() - 1).min()
    return {"CAGR": cagr, "Vol": vol, "Sharpe": sharpe, "MaxDD": dd, "anni": years}


def run_backtest() -> tuple[pd.DataFrame, dict, pd.DataFrame]:
    prices, vix = download_prices()
    returns = prices.pct_change()

    eng = AllocationEngine()
    dates = prices.index
    start_idx = COV_WINDOW

    rows = []
    prev_weights = pd.Series(0.0, index=TICKERS)
    last_erc_idx = -10**9

    for i in range(start_idx, len(dates)):
        d = dates[i]

        # ricalcolo ERC settimanale (ogni 5 giorni di borsa)
        if i - last_erc_idx >= 5:
            window = returns.iloc[i - COV_WINDOW : i]
            eng.compute_target_weights(window)
            last_erc_idx = i

        ret_today = returns.iloc[i]
        port_ret = float((prev_weights * ret_today.fillna(0.0)).sum())

        out = eng.step(d, prices.iloc[i - 1 : i + 1], portfolio_return=port_ret,
                       vix=float(vix.loc[d]) if np.isfinite(vix.loc[d]) else None)

        new_w = out["executed_weights"]
        turnover = float((new_w - prev_weights).abs().sum()) / 2.0
        cost = COST_PER_TURNOVER * turnover
        net_ret = port_ret - cost

        rows.append({
            "date": d,
            "net_return": net_ret,
            "gross_return": port_ret,
            "cost": cost,
            "turnover": turnover,
            "exposure": out["exposure"],
            "cb_exposure": out["cb_exposure"],
            "vol_scaling": out["vol_scaling"],
            "drawdown": out["drawdown"],
            "realized_vol": out["realized_vol"],
            "vix_regime": out["vix_regime"],
        })
        prev_weights = new_w

    daily = pd.DataFrame(rows).set_index("date")
    daily["equity"] = (1 + daily["net_return"]).cumprod()

    spy = (1 + returns["SPY"].iloc[start_idx:]).cumprod()
    spy.name = "SPY"
    daily["spy_equity"] = spy.reindex(daily.index).ffill()

    summary = {
        "motore": metrics(daily["net_return"]),
        "SPY": metrics(returns["SPY"].reindex(daily.index).fillna(0.0)),
        "vol_target_raggiunta": daily["realized_vol"].mean(),
        "turnover_medio_annuo": daily["turnover"].mean() * 252,
        "costo_annuo": daily["cost"].mean() * 252,
        "esposizione_media": daily["exposure"].mean(),
        "regimi": {},
    }
    for name, (a, b) in REGIMI.items():
        m = daily.loc[a:b]
        s = returns["SPY"].reindex(m.index).fillna(0.0)
        summary["regimi"][name] = {
            "motore": (1 + m["net_return"]).prod() - 1,
            "SPY": (1 + s).prod() - 1,
            "maxDD_motore": float((m["equity"] / m["equity"].cummax() - 1).min()),
        }
    return daily, summary, prices


def main() -> None:
    daily, summary, _ = run_backtest()

    out_csv = Path(__file__).parent / "engine_backtest_equity.csv"
    daily.to_csv(out_csv)

    def pct(x: float) -> str:
        return f"{x * 100:.2f}%"

    lines = [
        "# Backtest E3 — Motore di allocazione disciplinato",
        "",
        f"Periodo: {daily.index[0].date()} → {daily.index[-1].date()} "
        f"({summary['motore']['anni']:.1f} anni). Dati: yfinance, prezzi aggiustati.",
        f"Costo modellato: {COST_PER_TURNOVER * 1e4:.0f} bps per unità di turnover one-way.",
        "",
        "## Risultati complessivi (netti dei costi)",
        "",
        "| Metrica | Motore | SPY buy&hold |",
        "|---|---|---|",
    ]
    m, s = summary["motore"], summary["SPY"]
    for k, label in [("CAGR", "CAGR"), ("Vol", "Vol realizzata"), ("Sharpe", "Sharpe"), ("MaxDD", "Max drawdown")]:
        fmt = (lambda x: f"{x:.2f}") if k == "Sharpe" else pct
        lines.append(f"| {label} | {fmt(m[k])} | {fmt(s[k])} |")
    lines += [
        "",
        f"- Vol realizzata media del motore: {pct(summary['vol_target_raggiunta'])} (target 12%)",
        f"- Turnover medio: {summary['turnover_medio_annuo']:.2f}x/anno",
        f"- Costo medio: {pct(summary['costo_annuo'])}/anno",
        f"- Esposizione media: {pct(summary['esposizione_media'])}",
        "",
        "## Regimi di mercato",
        "",
        "| Regime | Motore | SPY | MaxDD motore |",
        "|---|---|---|---|",
    ]
    for name, r in summary["regimi"].items():
        lines.append(f"| {name} | {pct(r['motore'])} | {pct(r['SPY'])} | {pct(r['maxDD_motore'])} |")

    lines += [
        "",
        "## Note oneste",
        "",
        "- Numeri prodotti dal run reale (`python scripts/backtest_engine.py`), non interpretati.",
        "- La vol realizzata media resta sotto il target 12%: con scaling vincolato a [0,1] "
        "(nessuna leva) il motore non può aumentare l'esposizione quando la vol ERC è bassa.",
        "- L'esposizione unlevered e il circuit breaker riducono il rendimento nei bull market: "
        "il confronto con SPY va letto alla luce dei limiti dichiarati in §9 del design.",
        f"- Equity curve: `scripts/engine_backtest_equity.csv`.",
    ]

    out_md = Path(__file__).resolve().parents[1] / "docs" / "ENGINE_BACKTEST_RESULTS.md"
    out_md.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
