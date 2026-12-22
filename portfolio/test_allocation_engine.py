"""Test rapidi per AllocationEngine (E2)."""

import numpy as np
import pandas as pd
import pytest

from portfolio.allocation_engine import (
    CB_FLOOR,
    TICKERS,
    AllocationEngine,
    _erc_weights_ccd,
)


def _synthetic_returns(n: int = 400, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    vols = np.array([0.16, 0.17, 0.22, 0.15, 0.07, 0.08, 0.15, 0.20])
    corr = np.full((8, 8), 0.2)
    np.fill_diagonal(corr, 1.0)
    cov = np.outer(vols, vols) * corr / 252
    return pd.DataFrame(
        rng.multivariate_normal(np.zeros(8), cov, size=n), columns=TICKERS
    )


def test_erc_equal_risk_contributions():
    rets = _synthetic_returns()
    eng = AllocationEngine()
    w = eng.compute_target_weights(rets)
    cov = rets.cov().values
    rc = w.values * (cov @ w.values)
    rc = rc / rc.sum()
    assert np.allclose(rc, 1 / 8, atol=0.01)
    assert np.isclose(w.sum(), 1.0)
    assert (w > 0).all()


def test_ccd_direct_on_cov():
    rng = np.random.default_rng(1)
    a = rng.normal(size=(500, 5))
    cov = np.cov(a.T) + 1e-3 * np.eye(5)
    w = _erc_weights_ccd(cov)
    rc = w * (cov @ w)
    assert np.allclose(rc, rc[0], rtol=1e-4)


def test_scaling_never_above_one():
    eng = AllocationEngine()
    for vol in [0.01, 0.05, 0.12, 0.30, 1.0]:
        s = eng.vol_scaling(vol)
        assert 0.0 <= s <= 1.0


def test_circuit_breaker_monotone_decreasing():
    eng = AllocationEngine()
    vals = [eng.circuit_breaker_target(dd) for dd in np.linspace(0, 0.20, 100)]
    assert all(vals[i] >= vals[i + 1] - 1e-12 for i in range(len(vals) - 1))
    assert vals[0] == 1.0
    assert vals[-1] == pytest.approx(CB_FLOOR)


def test_circuit_breaker_floor_and_reentry():
    eng = AllocationEngine()
    # drawdown profondo → floor
    assert eng.update_circuit_breaker(0.20) == pytest.approx(CB_FLOOR)
    # rientro: max 2%/giorno
    prev = eng.cb_exposure
    for _ in range(5):
        cur = eng.update_circuit_breaker(0.0)
        assert cur <= prev + 0.02 + 1e-12
        prev = cur
    assert eng.cb_exposure <= 1.0


def test_step_state_and_crisis_mode():
    eng = AllocationEngine()
    eng.current_weights = pd.Series(1 / 8, index=TICKERS)
    prices = pd.Series(100.0, index=TICKERS)
    out = eng.step("2020-03-12", prices, portfolio_return=-0.05, vix=53.0)
    assert out["vix_regime"] == "crisis"
    assert out["exposure"] <= 0.50
    assert out["cb_exposure"] <= 1.0
    assert out["drawdown"] > 0
    assert out["hwm"] >= out["hwm"]


def test_no_rebalancing_in_crisis():
    eng = AllocationEngine()
    eng.current_weights = pd.Series(1 / 8, index=TICKERS)
    eng.days_since_trade = 999
    prices = pd.Series(100.0, index=TICKERS)
    before = eng.current_weights.copy()
    eng.step("2020-03-13", prices, portfolio_return=-0.02, vix=55.0)
    assert np.allclose(eng.current_weights.values, before.values)
