"""Allocation Engine — ERC + vol targeting unlevered + circuit breaker.

Implementa E2 di docs/EXECUTION_ENGINE_DESIGN.md. Parametri congelati (§10):
universo 8 ETF, Ledoit-Wolf T=252 ricalcolo settimanale, EWMA λ=0.94,
vol target 12% unlevered (scaling in [0,1]), smoothing β=0.9,
ribilanciamento pesi settimanale / transazioni mensili + soglia 5%,
circuit breaker lineare a tratti 8%/15% floor 30% rientro max 2%/giorno,
filtro regime VIX secondario >30/>40.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf

TICKERS = ["SPY", "VEA", "VWO", "TLT", "IEF", "TIP", "GLD", "DJP"]

COV_WINDOW = 252
VOL_TARGET = 0.12
EWMA_LAMBDA = 0.94
SMOOTHING_BETA = 0.90
REBAL_TRADE_DAYS = 21
DEVIATION_THRESHOLD = 0.05

CB_DD_START = 0.08
CB_DD_FULL = 0.15
CB_FLOOR = 0.30
CB_REENTRY_DAILY = 0.02

VIX_STRESS = 30.0
VIX_CRISIS = 40.0
CRISIS_MAX_EXPOSURE = 0.50


def _erc_weights_ccd(cov: np.ndarray, tol: float = 1e-10, max_iter: int = 10_000) -> np.ndarray:
    """Pesi ERC via cyclical coordinate descent (Griveau-Billion et al.).

    Per ogni coordinata i, con RC_i = w_i(Σw)_i = b_i w_i^2 + c_i w_i
    (b_i = Σ_ii, c_i = (Σw)_i - Σ_ii w_i), minimizzare F = Σ_{i,j}(RC_i-RC_j)^2
    dà la condizione RC_i = S/(n-1) con S = Σ_{j≠i} RC_j, cioè l'update chiuso
    w_i = (-c_i + sqrt(c_i^2 + 4 b_i S / (n-1))) / (2 b_i).
    """
    n = cov.shape[0]
    w = np.full(n, 1.0 / np.sqrt(n))
    w /= w.sum()
    for _ in range(max_iter):
        w_prev = w.copy()
        for i in range(n):
            sigma_w = cov @ w
            b_i = cov[i, i]
            c_i = sigma_w[i] - b_i * w[i]
            others = np.arange(n) != i
            s_i = float((w[others] * sigma_w[others]).sum())
            disc = c_i**2 + 4.0 * b_i * s_i / (n - 1)
            if disc < 0:
                continue
            w[i] = (-c_i + np.sqrt(disc)) / (2.0 * b_i)
        if np.max(np.abs(w - w_prev)) < tol:
            break
    return w / w.sum()


class AllocationEngine:
    """Motore di allocazione disciplinato (E2)."""

    def __init__(self, tickers: list[str] | None = None):
        self.tickers = list(tickers) if tickers else list(TICKERS)
        self.n = len(self.tickers)

        self.target_weights = pd.Series(1.0 / self.n, index=self.tickers)
        self.current_weights = pd.Series(0.0, index=self.tickers)
        self.ewma_var: float | None = None
        self.smoothed_scaling = 1.0
        self.cb_exposure = 1.0
        self.hwm = 1.0
        self.portfolio_value = 1.0
        self.drawdown = 0.0
        self.vix_regime = "normal"  # normal | stress | crisis
        self.days_since_trade = 10**9

    # ------------------------------------------------------------------ ERC
    def compute_target_weights(self, returns_window: pd.DataFrame) -> pd.Series:
        """Pesi ERC da Ledoit-Wolf su una finestra di rendimenti daily."""
        rets = returns_window[self.tickers].dropna()
        if len(rets) < 60:
            return self.target_weights
        cov = LedoitWolf().fit(rets.values).covariance_
        w = _erc_weights_ccd(cov)
        self.target_weights = pd.Series(w, index=self.tickers)
        return self.target_weights

    # ------------------------------------------------------- vol targeting
    def update_ewma_vol(self, portfolio_return: float, short_window: bool = False) -> float:
        """Vol realizzata annualizzata via EWMA λ=0.94 (0.90 in stress VIX>30)."""
        lam = 0.90 if short_window else EWMA_LAMBDA
        if self.ewma_var is None:
            self.ewma_var = portfolio_return**2
        else:
            self.ewma_var = lam * self.ewma_var + (1 - lam) * portfolio_return**2
        return float(np.sqrt(max(self.ewma_var, 0.0) * 252))

    def vol_scaling(self, realized_vol: float) -> float:
        """Scaling unlevered in [0,1], smoothed con β=0.9."""
        raw = min(1.0, VOL_TARGET / realized_vol) if realized_vol > 0 else 1.0
        self.smoothed_scaling = SMOOTHING_BETA * self.smoothed_scaling + (1 - SMOOTHING_BETA) * raw
        return float(min(1.0, max(0.0, self.smoothed_scaling)))

    # ------------------------------------------------------ circuit breaker
    def circuit_breaker_target(self, drawdown: float, vix: float | None = None) -> float:
        """Esposizione target: lineare a tratti 8%/15%, floor 30%."""
        dd_start = CB_DD_START
        if vix is not None and vix > VIX_STRESS:
            dd_start = CB_DD_START * 0.75  # soglia abbassata in stress
        if drawdown < dd_start:
            return 1.0
        if drawdown >= CB_DD_FULL:
            return CB_FLOOR
        frac = (drawdown - dd_start) / (CB_DD_FULL - dd_start)
        return 1.0 - frac * (1.0 - CB_FLOOR)

    def update_circuit_breaker(self, drawdown: float, vix: float | None = None) -> float:
        """Aggiorna l'esposizione CB: tagli immediati, rientro max 2%/giorno."""
        target = self.circuit_breaker_target(drawdown, vix)
        if target < self.cb_exposure:
            self.cb_exposure = target
        else:
            self.cb_exposure = min(target, self.cb_exposure + CB_REENTRY_DAILY, 1.0)
        return float(self.cb_exposure)

    # ----------------------------------------------------------------- step
    def step(
        self,
        date,
        prices: pd.Series | None = None,
        portfolio_return: float | None = None,
        vix: float | None = None,
    ) -> dict:
        """Avanza di un giorno: aggiorna stato e produce i pesi eseguibili.

        prices: prezzi correnti degli ETF (per il drift dei pesi correnti).
        portfolio_return: rendimento del giorno del portafoglio; se None resta
            neutro (0.0).
        """
        ret = float(portfolio_return) if portfolio_return is not None else 0.0

        self.portfolio_value *= 1.0 + ret
        self.hwm = max(self.hwm, self.portfolio_value)
        self.drawdown = 1.0 - self.portfolio_value / self.hwm

        if vix is None:
            self.vix_regime = "normal"
        elif vix > VIX_CRISIS:
            self.vix_regime = "crisis"
        elif vix > VIX_STRESS:
            self.vix_regime = "stress"
        else:
            self.vix_regime = "normal"

        realized_vol = self.update_ewma_vol(ret, short_window=self.vix_regime != "normal")
        vol_scaling = self.vol_scaling(realized_vol)
        cb = self.update_circuit_breaker(self.drawdown, vix)

        exposure = vol_scaling * cb
        if self.vix_regime == "crisis":
            exposure = min(exposure, CRISIS_MAX_EXPOSURE)

        self.days_since_trade += 1

        executed = self.current_weights.copy()
        if self.vix_regime != "crisis":
            deviation = (self.current_weights - self.target_weights * exposure).abs()
            due_trade = self.days_since_trade >= REBAL_TRADE_DAYS or bool(
                (deviation > DEVIATION_THRESHOLD).any()
            )
            if due_trade:
                executed = self.target_weights * exposure
                self.days_since_trade = 0
        self.current_weights = executed

        return {
            "date": date,
            "target_weights": self.target_weights.copy(),
            "executed_weights": self.current_weights.copy(),
            "exposure": float(exposure),
            "vol_scaling": float(vol_scaling),
            "cb_exposure": float(self.cb_exposure),
            "drawdown": float(self.drawdown),
            "hwm": float(self.hwm),
            "realized_vol": realized_vol,
            "vix_regime": self.vix_regime,
        }
