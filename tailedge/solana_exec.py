"""Solana RPC mint risk inspector & live Jupiter multi-size round-trip slippage ladder."""

from __future__ import annotations

import json
import math
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .coingecko import SOL_MINT, USDC_MINT

TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {ch: idx for idx, ch in enumerate(_B58_ALPHABET)}


def b58decode(text: str) -> bytes:
    if not text:
        return b""
    num = 0
    for ch in text:
        if ch not in _B58_INDEX:
            raise ValueError(f"Invalid Base58 character: {ch!r}")
        num = num * 58 + _B58_INDEX[ch]
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    leading_zeros = len(text) - len(text.lstrip("1"))
    return (b"\x00" * leading_zeros) + raw


def is_valid_solana_address(address: str) -> bool:
    try:
        return len(b58decode(address.strip())) == 32
    except ValueError:
        return False


def _ssl_context() -> ssl.SSLContext:
    for ca_path in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(ca_path):
            return ssl.create_default_context(cafile=ca_path)
    return ssl.create_default_context()


class SolanaExecutionClient:
    """Solana JSON-RPC mint risk inspector + Jupiter live slippage stress-tester."""

    def __init__(self, rpc_url: str, timeout_sec: float = 10.0) -> None:
        self.rpc_url = rpc_url
        self.timeout_sec = timeout_sec

    def _rpc(self, method: str, params: list[Any]) -> Any:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "TailEdge/0.1"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec, context=_ssl_context()) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("error"):
            raise RuntimeError(str(data["error"]))
        return data.get("result")

    def inspect_mint_risk(self, mint_address: str) -> dict[str, Any]:
        """Inspect a Solana mint via getAccountInfo for Token-2022 & authority risks."""
        if mint_address == SOL_MINT:
            return {
                "mint": SOL_MINT,
                "rpc_verified": True,
                "token_program": "native-sol",
                "is_token_2022": False,
                "mint_authority_active": False,
                "freeze_authority_active": False,
                "extensions": [],
                "risk_flags": [],
            }
        try:
            res = self._rpc("getAccountInfo", [mint_address, {"encoding": "jsonParsed"}])
        except Exception as exc:
            return {"mint": mint_address, "rpc_verified": False, "error": str(exc), "risk_flags": []}

        value = (res or {}).get("value")
        if not value:
            return {"mint": mint_address, "rpc_verified": False, "risk_flags": ["Mint account not found on RPC"]}

        owner = str(value.get("owner") or "")
        info = (((value.get("data") or {}).get("parsed") or {}).get("info") or {})
        raw_exts = info.get("extensions") or []
        ext_names = [str(e.get("extension")) for e in raw_exts if isinstance(e, dict) and e.get("extension")]
        is_t22 = owner == TOKEN_2022_PROGRAM_ID
        mint_active = info.get("mintAuthority") is not None
        freeze_active = info.get("freezeAuthority") is not None

        flags: list[str] = []
        if mint_active:
            flags.append("Active mint authority (supply can be inflated)")
        if freeze_active:
            flags.append("Active freeze authority (balances can be frozen)")
        if "transferFeeConfig" in ext_names:
            flags.append("Token-2022 transfer fee extension active")
        if "permanentDelegate" in ext_names:
            flags.append("Token-2022 permanent delegate active")
        if "nonTransferable" in ext_names:
            flags.append("Token-2022 non-transferable (soulbound)")

        return {
            "mint": mint_address,
            "rpc_verified": True,
            "token_program": "spl-token-2022" if is_t22 else "spl-token",
            "is_token_2022": is_t22,
            "mint_authority_active": mint_active,
            "freeze_authority_active": freeze_active,
            "decimals": info.get("decimals"),
            "extensions": ext_names,
            "risk_flags": flags,
        }

    def _jupiter_quote(self, input_mint: str, output_mint: str, amount_raw: int) -> dict[str, Any] | None:
        qs = urllib.parse.urlencode(
            {
                "inputMint": input_mint,
                "outputMint": output_mint,
                "amount": str(amount_raw),
                "slippageBps": "50",
            }
        )
        url = f"https://lite-api.jup.ag/swap/v1/quote?{qs}"
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "TailEdge/0.1"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=8.0, context=_ssl_context()) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

    def measure_slippage_ladder(
        self,
        token_mint: str,
        sizes_usd: list[float] | None = None,
    ) -> list[dict[str, Any]]:
        """Measure live Jupiter round-trip (USDC -> token -> USDC) slippage across trade sizes."""
        sizes = sizes_usd or [500.0, 2500.0, 10000.0, 50000.0]
        if token_mint == USDC_MINT:
            return [
                {
                    "size_usd": s,
                    "round_trip_cost_pct": 0.0,
                    "one_way_slippage_bps": 0.0,
                    "buy_impact_pct": 0.0,
                    "sell_impact_pct": 0.0,
                    "routes": ["USDC Native"],
                    "status": "ok",
                }
                for s in sizes
            ]

        rows: list[dict[str, Any]] = []
        for size in sizes:
            in_usdc_raw = max(1_000_000, int(round(size * 1_000_000)))
            buy_q = self._jupiter_quote(USDC_MINT, token_mint, in_usdc_raw)
            if not buy_q or not buy_q.get("outAmount"):
                rows.append(
                    {
                        "size_usd": size,
                        "round_trip_cost_pct": None,
                        "one_way_slippage_bps": None,
                        "buy_impact_pct": None,
                        "sell_impact_pct": None,
                        "routes": [],
                        "status": "no_route",
                    }
                )
                continue

            token_out_raw = int(buy_q["outAmount"])
            sell_q = self._jupiter_quote(token_mint, USDC_MINT, token_out_raw)
            if not sell_q or not sell_q.get("outAmount"):
                rows.append(
                    {
                        "size_usd": size,
                        "round_trip_cost_pct": None,
                        "one_way_slippage_bps": None,
                        "buy_impact_pct": round(float(buy_q.get("priceImpactPct") or 0) * 100.0, 4),
                        "sell_impact_pct": None,
                        "routes": _extract_routes(buy_q),
                        "status": "sell_no_route",
                    }
                )
                continue

            usdc_back_raw = int(sell_q["outAmount"])
            rt_cost_pct = max(0.0, ((in_usdc_raw - usdc_back_raw) / in_usdc_raw) * 100.0)
            one_way_bps = round((rt_cost_pct / 2.0) * 100.0, 2)
            routes = list(dict.fromkeys(_extract_routes(buy_q) + _extract_routes(sell_q)))[:4]

            rows.append(
                {
                    "size_usd": size,
                    "round_trip_cost_pct": round(rt_cost_pct, 4),
                    "one_way_slippage_bps": one_way_bps,
                    "buy_impact_pct": round(float(buy_q.get("priceImpactPct") or 0) * 100.0, 4),
                    "sell_impact_pct": round(float(sell_q.get("priceImpactPct") or 0) * 100.0, 4),
                    "routes": routes,
                    "status": "ok",
                }
            )
        return rows


def _extract_routes(quote: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for leg in quote.get("routePlan") or []:
        lbl = str(((leg.get("swapInfo") or {}).get("label")) or "").strip()
        if lbl and lbl not in out:
            out.append(lbl)
    return out


def compute_optimal_twap_split(
    ladder: list[dict[str, Any]],
    target_size_usd: float = 10000.0,
    hourly_vol_pct: float = 1.8,
    chunk_interval_min: float = 5.0,
    risk_aversion: float = 1.0,
) -> dict[str, Any]:
    """Compute optimal TWAP & Almgren-Chriss (2001) volatility-adjusted execution split."""
    valid = sorted(
        [r for r in ladder if r.get("status") == "ok" and r.get("one_way_slippage_bps") is not None and r.get("size_usd", 0) > 0],
        key=lambda r: float(r["size_usd"]),
    )
    if len(valid) < 2:
        return {"available": False, "summary": "Insufficient Jupiter ladder rungs for TWAP split optimization."}

    # Match or pick nearest rung >= target_size_usd (fallback to largest rung)
    target_rung = next((r for r in valid if float(r["size_usd"]) >= target_size_usd), valid[-1])
    target_sz = float(target_rung["size_usd"])
    single_bps = float(target_rung["one_way_slippage_bps"])
    single_rt_usd = round(target_sz * (single_bps * 2.0 / 10000.0), 2)

    best: dict[str, Any] | None = None
    for r in valid:
        chunk_sz = float(r["size_usd"])
        if chunk_sz >= target_sz:
            continue
        chunks = max(2, int(round(target_sz / chunk_sz)))
        if chunks > 25:
            continue
        chunk_bps = float(r["one_way_slippage_bps"])
        # Account for Solana priority + base tx fees (~$0.01 per round-trip chunk)
        split_rt_usd = round(target_sz * (chunk_bps * 2.0 / 10000.0) + chunks * 0.01, 2)
        savings_usd = round(single_rt_usd - split_rt_usd, 2)
        savings_bps = round(single_bps - chunk_bps, 2)
        if best is None or split_rt_usd < best["split_rt_usd"]:
            best = {
                "available": True,
                "target_size_usd": target_sz,
                "single_shot_bps": round(single_bps, 2),
                "single_shot_rt_usd": single_rt_usd,
                "optimal_chunk_usd": chunk_sz,
                "num_chunks": chunks,
                "split_one_way_bps": round(chunk_bps, 2),
                "split_rt_usd": split_rt_usd,
                "savings_usd": max(0.0, savings_usd),
                "savings_bps": max(0.0, savings_bps),
                "summary": (
                    f"Split ${target_sz:,.0f} into {chunks} × ${chunk_sz:,.0f} TWAP chunks to cut 1-way slippage "
                    f"from {single_bps:.1f} → {chunk_bps:.1f} bps (saving ${max(0.0, savings_usd):,.2f} / round-trip)."
                    if savings_usd > 0.5
                    else f"Single-shot ${target_sz:,.0f} execution ({single_bps:.1f} bps) is already near-optimal."
                ),
            }

    if not best:
        return {"available": False, "summary": "Order size is already at the smallest measured ladder rung."}

    # Almgren-Chriss (2001) Optimal Execution: minimize Impact(N) + Timing Volatility Risk(N)
    q1, bps1 = float(valid[0]["size_usd"]), max(0.5, float(valid[0]["one_way_slippage_bps"]))
    q2, bps2 = float(valid[-1]["size_usd"]), max(0.5, float(valid[-1]["one_way_slippage_bps"]))
    if q2 > q1 and bps2 > bps1:
        gamma = max(0.15, min(1.5, math.log(bps2 / bps1) / math.log(q2 / q1)))
    else:
        gamma = 0.5
    alpha = bps1 / ((q1 / 1000.0) ** gamma)
    sigma_hr = max(0.001, hourly_vol_pct / 100.0)

    ac_best: dict[str, Any] | None = None
    for n in range(1, 26):
        q = target_sz / n
        est_bps = max(0.5, alpha * ((q / 1000.0) ** gamma))
        imp_usd = target_sz * (2.0 * est_bps / 10000.0) + 0.01 * n
        t_hr = ((n - 1) * chunk_interval_min) / 60.0
        vol_risk_usd = risk_aversion * target_sz * sigma_hr * math.sqrt(t_hr / 3.0)
        total_j = imp_usd + vol_risk_usd
        if ac_best is None or total_j < ac_best["total_ac_cost_usd"]:
            horizon_m = round((n - 1) * chunk_interval_min, 1)
            ac_best = {
                "optimal_chunks": n,
                "chunk_usd": round(q, 2),
                "horizon_min": horizon_m,
                "impact_cost_usd": round(imp_usd, 2),
                "timing_risk_usd": round(vol_risk_usd, 2),
                "total_ac_cost_usd": round(total_j, 2),
                "power_law_gamma": round(gamma, 2),
                "summary": (
                    f"Almgren-Chriss Optimal: {n} × ${q:,.0f} over {horizon_m:.0f}m "
                    f"(Impact ${imp_usd:,.2f} + Vol Risk ${vol_risk_usd:,.2f})."
                ),
            }
    best["almgren_chriss"] = ac_best
    return best
