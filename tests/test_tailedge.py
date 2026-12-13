"""Unit and HTTP integration tests for TailEdge."""

from __future__ import annotations

import io
import json
import math
import tempfile
import unittest
from pathlib import Path

from tailedge.app import TailEdgeApp, make_handler
from tailedge.backtest import run_backtest
from tailedge.coingecko import SOL_MINT, CoinGeckoMarketClient
from tailedge.config import Settings
from tailedge.lp_engine import optimize_lp_range, simulate_lp_position
from tailedge.solana_exec import compute_optimal_twap_split
from tailedge.store import PaperLogStore


def _synthetic_candles(prices: list[float], vol: float = 500_000.0) -> list[dict[str, float]]:
    base_ts = 1760000000.0
    return [
        {
            "ts": base_ts + i * 86400.0,
            "open": p,
            "high": p * 1.02,
            "low": p * 0.98,
            "close": p,
            "volume": vol,
        }
        for i, p in enumerate(prices)
    ]


class FakeMarketClient(CoinGeckoMarketClient):
    def get_token_snapshot(self, mint_address: str):
        return {
            "mint": mint_address,
            "symbol": "SOL",
            "name": "Solana",
            "decimals": 9,
            "price_usd": 100.0,
            "fdv_usd": 50_000_000_000.0,
            "market_cap_usd": 45_000_000_000.0,
            "volume_24h_usd": 1_500_000_000.0,
            "total_reserve_usd": 200_000_000.0,
            "gt_score": 95.0,
            "top_10_holders_pct": 18.0,
            "pools": [
                {
                    "address": "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2",
                    "name": "SOL / USDC 0.25%",
                    "dex": "raydium",
                    "tvl_usd": 12_000_000.0,
                    "volume_24h_usd": 4_500_000.0,
                    "turnover_ratio": 0.375,
                    "fee_tier_pct": 0.25,
                    "est_fee_apr_pct": 34.22,
                    "pool_created_at": "2023-01-01T00:00:00Z",
                    "price_usd": 100.0,
                    "price_change_24h_pct": 2.4,
                }
            ],
        }

    def get_pool_ohlcv(self, pool_address: str, timeframe: str = "day", aggregate: int = 1, limit: int = 90):
        # Clear oscillation so EMA & RSI strategies both trigger real fills
        prices = [100.0 + 18.0 * math.sin(i / 4.0) + i * 0.25 for i in range(45)]
        return _synthetic_candles(prices, vol=2_000_000.0)


class FakeSolanaExec:
    def inspect_mint_risk(self, mint_address: str):
        return {
            "mint": mint_address,
            "rpc_verified": True,
            "token_program": "spl-token",
            "is_token_2022": False,
            "mint_authority_active": False,
            "freeze_authority_active": False,
            "extensions": [],
            "risk_flags": [],
        }

    def measure_slippage_ladder(self, token_mint: str, sizes_usd=None):
        return [
            {
                "size_usd": 500.0,
                "round_trip_cost_pct": 0.12,
                "one_way_slippage_bps": 6.0,
                "buy_impact_pct": 0.05,
                "sell_impact_pct": 0.05,
                "routes": ["Whirlpool"],
                "status": "ok",
            },
            {
                "size_usd": 50000.0,
                "round_trip_cost_pct": 1.4,
                "one_way_slippage_bps": 70.0,
                "buy_impact_pct": 0.65,
                "sell_impact_pct": 0.68,
                "routes": ["Raydium CLMM", "Meteora"],
                "status": "ok",
            },
        ]


class QuantEngineUnitTests(unittest.TestCase):
    def test_backtester_execution_drag_and_metrics(self) -> None:
        prices = [100.0 + 15.0 * math.sin(i / 3.5) for i in range(50)]
        candles = _synthetic_candles(prices)
        res = run_backtest(
            candles=candles,
            strategy="ema_cross",
            capital_usd=2000.0,
            fee_bps=25.0,
            slippage_bps=40.0,
        )
        s = res["summary"]
        self.assertGreater(s["num_trades"], 0)
        self.assertGreater(s["final_ideal_usd"], s["final_net_usd"])
        self.assertGreater(s["execution_drag_usd"], 0.0)
        self.assertGreaterEqual(s["max_drawdown_pct"], 0.0)

        dca = run_backtest(candles=candles, strategy="dca", capital_usd=1000.0, fee_bps=25.0, slippage_bps=25.0)
        self.assertGreater(dca["summary"]["num_trades"], 3)

        rsi = run_backtest(candles=candles, strategy="rsi_reversion", capital_usd=1000.0, fee_bps=25.0, slippage_bps=25.0)
        self.assertEqual(len(rsi["equity_curve"]), 50)

        # Crash scenario verifying Stop-Loss guardrail caps drawdown & flags slippage cap breach
        crash_prices = [100.0, 102.0, 106.0, 110.0, 114.0, 118.0, 80.0, 60.0, 40.0, 25.0]
        crash = run_backtest(
            candles=_synthetic_candles(crash_prices),
            strategy="ema_cross",
            capital_usd=1000.0,
            fee_bps=25.0,
            slippage_bps=120.0,
            fast_period=2,
            slow_period=4,
            stop_loss_pct=15.0,
            max_slippage_bps=100.0,
        )
        self.assertTrue(crash["summary"]["slippage_guard_breached"])
        self.assertGreaterEqual(crash["summary"]["stop_loss_triggers"], 1)
        self.assertTrue(any(t["side"] == "STOP_LOSS" for t in crash["trades"]))
        self.assertGreaterEqual(crash["summary"]["cvar_95_pct"], crash["summary"]["var_95_pct"])
        self.assertGreaterEqual(crash["summary"]["half_kelly_pct"], 0.0)
        self.assertLessEqual(crash["summary"]["half_kelly_pct"], 50.0)

        twap = compute_optimal_twap_split(
            [
                {"size_usd": 500.0, "one_way_slippage_bps": 4.4, "status": "ok"},
                {"size_usd": 2500.0, "one_way_slippage_bps": 16.4, "status": "ok"},
                {"size_usd": 10000.0, "one_way_slippage_bps": 45.7, "status": "ok"},
            ],
            target_size_usd=10000.0,
        )
        self.assertTrue(twap["available"])
        self.assertEqual(twap["optimal_chunk_usd"], 500.0)
        self.assertGreater(twap["savings_usd"], 50.0)
        self.assertIn("almgren_chriss", twap)
        self.assertGreaterEqual(twap["almgren_chriss"]["optimal_chunks"], 1)

    def test_clmm_and_full_range_impermanent_loss_math(self) -> None:
        # Exact theoretical full-range IL at 2x price move: 2*sqrt(2)/(1+2) - 1 = -5.719%
        candles_2x = _synthetic_candles([100.0, 200.0], vol=0.0)
        full = simulate_lp_position(
            candles=candles_2x,
            capital_usd=1000.0,
            range_pct=0.0,
            fee_tier_pct=0.25,
            pool_tvl_usd=1_000_000.0,
        )
        self.assertAlmostEqual(full["summary"]["impermanent_loss_pct"], -5.72, places=1)
        self.assertEqual(full["summary"]["time_in_range_pct"], 100.0)

        # Bounded +-20% range when price drops to 50 -> below range, 0% fees on out-of-range candle
        candles_drop = _synthetic_candles([100.0, 95.0, 50.0], vol=1_000_000.0)
        bounded = simulate_lp_position(
            candles=candles_drop,
            capital_usd=1000.0,
            range_pct=20.0,
            fee_tier_pct=0.30,
            pool_tvl_usd=500_000.0,
        )
        self.assertEqual(bounded["summary"]["range_status"], "below_range_100pct_token")
        self.assertLess(bounded["summary"]["impermanent_loss_usd"], 0.0)
        self.assertGreater(bounded["summary"]["cumulative_fees_usd"], 0.0)

        opt = optimize_lp_range(
            candles=_synthetic_candles([100.0, 105.0, 96.0, 102.0, 98.0], vol=1_500_000.0),
            capital_usd=1000.0,
            fee_tier_pct=0.25,
            pool_tvl_usd=500_000.0,
        )
        by_rng = {r["range_pct"]: r["forward_7d_survival_pct"] for r in opt["frontier"]}
        self.assertLessEqual(by_rng[10.0], by_rng[50.0])
        self.assertEqual(by_rng[0.0], 100.0)
        self.assertEqual(len(opt["frontier"]), 7)
        self.assertIn(opt["optimal_range_pct"], [5.0, 10.0, 15.0, 25.0, 35.0, 50.0, 0.0])


class _FakeSocket:
    def __init__(self, raw_request: bytes) -> None:
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, buffering: int = -1):
        return self._rfile if "r" in mode else self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def raw_response(self) -> bytes:
        return self._wfile.getvalue()


class TailEdgeHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "tailedge_test.db"
        settings = Settings(
            coingecko_api_key="",
            coingecko_api_tier="public",
            solana_cluster="mainnet-beta",
            solana_rpc_url="https://api.mainnet-beta.solana.com",
            host="127.0.0.1",
            port=0,
            database_path=db_path,
        )
        self.app = TailEdgeApp(
            settings=settings,
            market=FakeMarketClient(settings),
            solana=FakeSolanaExec(),  # type: ignore[arg-type]
            store=PaperLogStore(db_path),
        )
        self.handler_cls = make_handler(self.app)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict | None = None):
        payload = json.dumps(body).encode("utf-8") if body is not None else b""
        lines = [
            f"{method} {path} HTTP/1.1",
            "Host: 127.0.0.1:8788",
            "Content-Type: application/json",
            f"Content-Length: {len(payload)}",
            "",
            "",
        ]
        sock = _FakeSocket("\r\n".join(lines).encode("utf-8") + payload)
        self.handler_cls(sock, ("127.0.0.1", 12345), None)  # type: ignore[arg-type]
        head, _, raw_body = sock.raw_response().partition(b"\r\n\r\n")
        head_lines = head.decode("utf-8").split("\r\n")
        status = int(head_lines[0].split(" ")[1])
        headers = {l.split(":", 1)[0].strip(): l.split(":", 1)[1].strip() for l in head_lines[1:] if ":" in l}
        parsed = json.loads(raw_body.decode("utf-8")) if "application/json" in headers.get("Content-Type", "") else raw_body.decode("utf-8")
        return status, parsed

    def test_full_api_workflow(self) -> None:
        st, html = self._req("/")
        self.assertEqual(st, 200)
        self.assertIn("TailEdge", html)

        st, tok = self._req(f"/api/token?mint={SOL_MINT}")
        self.assertEqual(st, 200)
        pool_addr = tok["token"]["pools"][0]["address"]

        st, lad = self._req(f"/api/slippage-ladder?mint={SOL_MINT}")
        self.assertEqual(st, 200)
        self.assertEqual(len(lad["ladder"]), 2)

        st, bt = self._req(f"/api/backtest?pool={pool_addr}&strategy=ema_cross&capital=2500&fee_bps=25&slippage_bps=35")
        self.assertEqual(st, 200)
        self.assertIn("execution_drag_usd", bt["backtest"]["summary"])

        st, lp = self._req(f"/api/lp-plan?pool={pool_addr}&capital=1000&range_pct=25&fee_tier_pct=0.25")
        self.assertEqual(st, 200)
        self.assertIn("impermanent_loss_usd", lp["lp"]["summary"])

        # Paper decision log CRUD
        st, created = self._req(
            "/api/paper-positions",
            method="POST",
            body={
                "kind": "lp",
                "symbol": "SOL",
                "mint": SOL_MINT,
                "pool_address": pool_addr,
                "pool_name": "SOL / USDC 0.25%",
                "capital_usd": 1000,
                "entry_price_usd": 100.0,
                "summary": lp["lp"]["summary"],
            },
        )
        self.assertEqual(st, 201)
        pos_id = created["position"]["id"]

        st, listed = self._req("/api/paper-positions")
        self.assertEqual(st, 200)
        self.assertEqual(len(listed["positions"]), 1)

        st, deleted = self._req(f"/api/paper-positions/{pos_id}", method="DELETE")
        self.assertEqual(st, 200)
        self.assertTrue(deleted["deleted"])


if __name__ == "__main__":
    unittest.main()
