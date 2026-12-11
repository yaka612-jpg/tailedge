"""HTTP application router for TailEdge."""

from __future__ import annotations

import json
import mimetypes
import re
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from .backtest import run_backtest
from .coingecko import PRESET_TOKENS, CoinGeckoMarketClient, DataSourceError
from .config import BASE_DIR, Settings
from .lp_engine import optimize_lp_range, simulate_lp_position
from .solana_exec import SolanaExecutionClient, compute_optimal_twap_split, is_valid_solana_address
from .store import PaperLogStore

STATIC_DIR = BASE_DIR / "static"


class TailEdgeApp:
    """Shared application services."""

    def __init__(
        self,
        settings: Settings,
        market: CoinGeckoMarketClient | None = None,
        solana: SolanaExecutionClient | None = None,
        store: PaperLogStore | None = None,
    ) -> None:
        self.settings = settings
        self.market = market or CoinGeckoMarketClient(settings)
        self.solana = solana or SolanaExecutionClient(settings.solana_rpc_url)
        self.store = store or PaperLogStore(settings.database_path)

    def handle_token(self, mint: str) -> tuple[int, dict[str, Any]]:
        if not is_valid_solana_address(mint):
            return 400, {"error": "Invalid Solana token mint address."}
        try:
            snap = self.market.get_token_snapshot(mint)
        except DataSourceError as exc:
            return 502, {"error": str(exc)}
        rpc_risk = self.solana.inspect_mint_risk(mint)
        return 200, {
            "token": snap,
            "rpc_risk": rpc_risk,
            "attribution": {
                "coingecko": "https://www.coingecko.com/en/api/?utm_source=tailedge&utm_medium=referral",
                "geckoterminal": "https://www.geckoterminal.com/?utm_source=tailedge&utm_medium=referral",
            },
        }

    def handle_slippage_ladder(self, mint: str, sizes_raw: str, target_usd: float = 10000.0) -> tuple[int, dict[str, Any]]:
        if not is_valid_solana_address(mint):
            return 400, {"error": "Invalid Solana token mint address."}
        sizes: list[float] = []
        for part in sizes_raw.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                val = float(part)
                if 10.0 <= val <= 1_000_000.0:
                    sizes.append(val)
            except ValueError:
                pass
        if not sizes:
            sizes = [500.0, 2500.0, 10000.0, 50000.0]
        ladder = self.solana.measure_slippage_ladder(mint, sizes[:5])
        twap_plan = compute_optimal_twap_split(ladder, target_size_usd=target_usd)
        return 200, {"mint": mint, "ladder": ladder, "twap_plan": twap_plan}

    def handle_backtest(self, qs: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
        pool = (qs.get("pool") or [""])[0].strip()
        if not is_valid_solana_address(pool):
            return 400, {"error": "Invalid Solana pool address."}
        strategy = (qs.get("strategy") or ["ema_cross"])[0].strip()
        timeframe = (qs.get("timeframe") or ["day"])[0].strip()
        try:
            limit = min(180, max(15, int((qs.get("limit") or ["90"])[0])))
            capital = float((qs.get("capital") or ["1000"])[0])
            fee_bps = float((qs.get("fee_bps") or ["25"])[0])
            slippage_bps = float((qs.get("slippage_bps") or ["35"])[0])
            fast_p = int((qs.get("fast") or ["7"])[0])
            slow_p = int((qs.get("slow") or ["21"])[0])
            stop_loss_pct = float((qs.get("stop_loss_pct") or ["0"])[0])
            max_slip_bps = float((qs.get("max_slippage_bps") or ["0"])[0])
        except ValueError:
            return 400, {"error": "Invalid numeric backtest parameters."}

        try:
            candles = self.market.get_pool_ohlcv(pool, timeframe=timeframe, aggregate=1, limit=limit)
        except DataSourceError as exc:
            return 502, {"error": str(exc)}

        if len(candles) < 5:
            return 404, {"error": "Not enough historical OHLCV candles available for this pool."}

        try:
            result = run_backtest(
                candles=candles,
                strategy=strategy,
                capital_usd=capital,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                fast_period=fast_p,
                slow_period=slow_p,
                stop_loss_pct=stop_loss_pct,
                max_slippage_bps=max_slip_bps,
            )
        except ValueError as exc:
            return 400, {"error": str(exc)}

        return 200, {"pool": pool, "timeframe": timeframe, "backtest": result}

    def handle_lp_plan(self, qs: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
        pool = (qs.get("pool") or [""])[0].strip()
        if not is_valid_solana_address(pool):
            return 400, {"error": "Invalid Solana pool address."}
        timeframe = (qs.get("timeframe") or ["day"])[0].strip()
        try:
            limit = min(180, max(10, int((qs.get("limit") or ["90"])[0])))
            capital = float((qs.get("capital") or ["1000"])[0])
            range_pct = float((qs.get("range_pct") or ["25"])[0])
            fee_tier_pct = float((qs.get("fee_tier_pct") or ["0.25"])[0])
            tvl_usd = float((qs.get("tvl_usd") or ["1000000"])[0])
        except ValueError:
            return 400, {"error": "Invalid numeric LP parameters."}

        try:
            candles = self.market.get_pool_ohlcv(pool, timeframe=timeframe, aggregate=1, limit=limit)
        except DataSourceError as exc:
            return 502, {"error": str(exc)}

        if len(candles) < 2:
            return 404, {"error": "Not enough historical OHLCV candles available for this pool."}

        try:
            result = simulate_lp_position(
                candles=candles,
                capital_usd=capital,
                range_pct=range_pct,
                fee_tier_pct=fee_tier_pct,
                pool_tvl_usd=tvl_usd,
            )
            optimizer = optimize_lp_range(
                candles=candles,
                capital_usd=capital,
                fee_tier_pct=fee_tier_pct,
                pool_tvl_usd=tvl_usd,
            )
        except ValueError as exc:
            return 400, {"error": str(exc)}

        return 200, {"pool": pool, "timeframe": timeframe, "lp": result, "optimizer": optimizer}

    def handle_create_paper_position(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        kind = str(body.get("kind", "trade")).strip().lower()
        if kind not in {"trade", "lp"}:
            return 400, {"error": "kind must be 'trade' or 'lp'."}
        symbol = str(body.get("symbol", "")).strip()
        mint = str(body.get("mint", "")).strip()
        pool_address = str(body.get("pool_address", "")).strip()
        pool_name = str(body.get("pool_name", "")).strip()
        if not symbol or not is_valid_solana_address(mint) or not is_valid_solana_address(pool_address):
            return 400, {"error": "Valid symbol, mint, and pool_address are required."}
        try:
            capital = float(body.get("capital_usd", 0))
            entry_price = float(body.get("entry_price_usd", 0))
        except (TypeError, ValueError):
            return 400, {"error": "Invalid capital_usd or entry_price_usd."}
        if capital <= 0 or entry_price <= 0:
            return 400, {"error": "capital_usd and entry_price_usd must be positive."}

        summary = body.get("summary") if isinstance(body.get("summary"), dict) else {}
        pos = self.store.create_position(
            kind=kind,
            symbol=symbol,
            mint=mint,
            pool_address=pool_address,
            pool_name=pool_name or symbol,
            capital_usd=capital,
            entry_price_usd=entry_price,
            summary=summary,
            wallet_address=str(body.get("wallet_address", "")),
            notes=str(body.get("notes", "")),
        )
        return 201, {"position": pos}


def make_handler(app: TailEdgeApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, file_path: Path) -> None:
            if not file_path.is_file():
                self._send_json(404, {"error": "Not found"})
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            if file_path.suffix == ".svg":
                mime = "image/svg+xml"
            elif file_path.suffix == ".js":
                mime = "application/javascript; charset=utf-8"
            elif file_path.suffix == ".css":
                mime = "text/css; charset=utf-8"
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict[str, Any] | None:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            if length > 1_000_000:
                return None
            try:
                parsed = json.loads(self.rfile.read(length).decode("utf-8"))
                return parsed if isinstance(parsed, dict) else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/":
                self._send_file(STATIC_DIR / "index.html")
                return
            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                target = (STATIC_DIR / rel).resolve()
                if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
                    self._send_json(403, {"error": "Forbidden"})
                    return
                self._send_file(target)
                return

            if path == "/api/health":
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "coingecko_tier": app.settings.coingecko_api_tier,
                        "coingecko_key_configured": bool(app.settings.coingecko_api_key),
                        "solana_cluster": app.settings.solana_cluster,
                        "preset_tokens": PRESET_TOKENS,
                    },
                )
                return

            if path == "/api/token":
                mint = (qs.get("mint") or [PRESET_TOKENS[0]["mint"]])[0].strip()
                code, payload = app.handle_token(mint)
                self._send_json(code, payload)
                return

            if path == "/api/slippage-ladder":
                mint = (qs.get("mint") or [PRESET_TOKENS[0]["mint"]])[0].strip()
                sizes = (qs.get("sizes") or ["500,2500,10000,50000"])[0]
                try:
                    target_usd = float((qs.get("target_usd") or ["10000"])[0])
                except ValueError:
                    target_usd = 10000.0
                code, payload = app.handle_slippage_ladder(mint, sizes, target_usd=target_usd)
                self._send_json(code, payload)
                return

            if path == "/api/backtest":
                code, payload = app.handle_backtest(qs)
                self._send_json(code, payload)
                return

            if path == "/api/lp-plan":
                code, payload = app.handle_lp_plan(qs)
                self._send_json(code, payload)
                return

            if path == "/api/paper-positions":
                self._send_json(200, {"positions": app.store.list_positions(limit=30)})
                return

            self._send_json(404, {"error": f"Unknown route: {path}"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            body = self._read_json()
            if body is None:
                self._send_json(400, {"error": "Invalid JSON body."})
                return
            if parsed.path == "/api/paper-positions":
                code, payload = app.handle_create_paper_position(body)
                self._send_json(code, payload)
                return
            self._send_json(404, {"error": f"Unknown route: {parsed.path}"})

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            m = re.fullmatch(r"/api/paper-positions/([A-Za-z0-9_-]+)", parsed.path)
            if m:
                deleted = app.store.delete_position(m.group(1))
                if not deleted:
                    self._send_json(404, {"error": "Position not found"})
                    return
                self._send_json(200, {"deleted": True})
                return
            self._send_json(404, {"error": f"Unknown route: {parsed.path}"})

    return Handler
