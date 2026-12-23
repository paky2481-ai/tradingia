"""Test offline del backend web TradingIA.

I test non richiedono rete: il data feed viene sostituito con stub.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from web.server import TradingWebApp, create_app, json_safe


class JsonSafeTests(unittest.TestCase):
    def test_serializes_datetime_and_nan(self):
        payload = json_safe({
            "when": datetime(2026, 1, 2, 3, 4, 5),
            "bad": float("nan"),
            "nested": [1, {"ok": True}],
        })
        self.assertEqual(payload["when"], "2026-01-02T03:04:05")
        self.assertIsNone(payload["bad"])
        self.assertEqual(payload["nested"], [1, {"ok": True}])

    def test_serializes_numpy_scalar(self):
        import numpy as np

        self.assertEqual(json_safe(np.float64(1.25)), 1.25)
        self.assertEqual(json_safe(np.int64(7)), 7)


class ServerRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_health(self):
        resp = await self.client.get("/api/health")
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["status"], "ok")

    async def test_instruments(self):
        resp = await self.client.get("/api/instruments")
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data["instruments"])
        self.assertIn("symbol", data["instruments"][0])

    async def test_settings_hides_credentials(self):
        resp = await self.client.get("/api/settings")
        self.assertEqual(resp.status, 200)
        raw = await resp.text()
        data = json.loads(raw)
        self.assertNotIn("telegram_token", raw)
        self.assertNotIn("api_key", raw)
        self.assertNotIn("secret", raw)
        self.assertIn("risk", data)

    async def test_ohlcv_requires_symbol(self):
        resp = await self.client.get("/api/ohlcv")
        self.assertEqual(resp.status, 400)

    async def test_ohlcv_rejects_invalid_timeframe(self):
        resp = await self.client.get("/api/ohlcv?symbol=EURUSD=X&timeframe=17s")
        self.assertEqual(resp.status, 400)

    async def test_order_requires_running_engine(self):
        resp = await self.client.post("/api/orders", json={
            "symbol": "EURUSD=X",
            "direction": "buy",
            "quantity": 1000,
        })
        self.assertEqual(resp.status, 409)

    async def test_order_validates_direction(self):
        resp = await self.client.post("/api/orders", json={
            "symbol": "EURUSD=X",
            "direction": "sideways",
            "quantity": 1000,
        })
        self.assertEqual(resp.status, 400)

    async def test_engine_start_uses_configured_defaults(self):
        from unittest.mock import AsyncMock

        from web.server import APP_STATE_KEY

        state = self.app[APP_STATE_KEY]
        state.default_capital = 2500.0
        state.default_mode = "paper"
        state.start_engine = AsyncMock()

        resp = await self.client.post("/api/engine/start", json={})
        self.assertEqual(resp.status, 200)
        state.start_engine.assert_awaited_once_with(capital=2500.0, mode="paper")

    async def test_live_engine_requires_explicit_opt_in(self):
        resp = await self.client.post("/api/engine/start", json={
            "capital": 1000,
            "mode": "live",
        })
        self.assertEqual(resp.status, 403)

    async def test_live_engine_with_opt_in_still_requires_real_broker(self):
        """Con opt-in attivo, il live parte solo se un broker live è configurato."""
        with patch.dict("os.environ", {"TRADINGIA_WEB_ALLOW_LIVE": "1"}):
            with patch("config.settings.settings.broker.active_broker", "paper"):
                resp = await self.client.post("/api/engine/start", json={
                    "capital": 1000,
                    "mode": "live",
                })
                self.assertEqual(resp.status, 500)
                body = await resp.json()
                self.assertIn("paper", body["error"].lower())

        status = await (await self.client.get("/api/status")).json()
        self.assertFalse(status["engine_running"])

    async def test_backtest_validates_strategy(self):
        resp = await self.client.post("/api/backtest", json={
            "symbol": "EURUSD=X",
            "strategy": "not_a_strategy",
            "timeframe": "1h",
            "capital": 10000,
            "days": 30,
        })
        self.assertEqual(resp.status, 400)

    async def test_index_served(self):
        resp = await self.client.get("/")
        self.assertEqual(resp.status, 200)
        text = await resp.text()
        self.assertIn("TradingIA", text)
        self.assertIn("app.js", text)


class EventBufferTests(unittest.TestCase):
    def test_record_event_is_json_safe(self):
        state = TradingWebApp()
        state.record_event("log", "test", symbol="EURUSD=X")
        self.assertEqual(len(state.event_log), 1)
        self.assertEqual(state.event_log[0]["type"], "log")
        self.assertIn("time", state.event_log[0])


if __name__ == "__main__":
    unittest.main()
