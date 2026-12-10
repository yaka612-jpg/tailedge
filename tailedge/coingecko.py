"""CoinGecko Onchain (Solana) & GeckoTerminal client for pool OHLCV, top pools, and token metrics."""

from __future__ import annotations

import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .config import Settings

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
SOL_MINT = "So11111111111111111111111111111111111111112"

PRESET_TOKENS: list[dict[str, Any]] = [
    {
        "symbol": "SOL",
        "name": "Solana",
        "mint": SOL_MINT,
        "decimals": 9,
        "category": "Major",
    },
    {
        "symbol": "JUP",
        "name": "Jupiter",
        "mint": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
        "decimals": 6,
        "category": "DeFi",
    },
    {
        "symbol": "ORCA",
        "name": "Orca",
        "mint": "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE",
        "decimals": 6,
        "category": "DeFi",
    },
    {
        "symbol": "BONK",
        "name": "Bonk",
        "mint": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        "decimals": 5,
        "category": "Long-Tail",
    },
    {
        "symbol": "WIF",
        "name": "dogwifhat",
        "mint": "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
        "decimals": 6,
        "category": "Long-Tail",
    },
    {
        "symbol": "PYTH",
        "name": "Pyth Network",
        "mint": "HZ1JovNiVvGrGNiiYvEozEVgZ58xaU3RKwX8eACQBCt3",
        "decimals": 6,
        "category": "Infra",
    },
    {
        "symbol": "RAY",
        "name": "Raydium",
        "mint": "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R",
        "decimals": 6,
        "category": "DeFi",
    },
    {
        "symbol": "USDY",
        "name": "Ondo US Dollar Yield",
        "mint": "A1KLoBrKBde8Ty9qtNQUtq3C2ortoC3u7twggz7sEto6",
        "decimals": 6,
        "category": "RWA",
    },
    {
        "symbol": "BOME",
        "name": "BOOK OF MEME",
        "mint": "ukHH6c7mMyiWCf1b9pnWe25TSpkDDt3H5pQZgZ74J82",
        "decimals": 6,
        "category": "Drawdown Stress",
    },
]

PRESET_BY_MINT = {t["mint"]: t for t in PRESET_TOKENS}


def _ssl_context() -> ssl.SSLContext:
    for ca_path in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(ca_path):
            return ssl.create_default_context(cafile=ca_path)
    return ssl.create_default_context()


class DataSourceError(RuntimeError):
    """Raised when CoinGecko / GeckoTerminal requests fail."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class _CacheEntry:
    expires_at: float
    value: Any


class CoinGeckoMarketClient:
    """Thread-safe CoinGecko Pro/Demo Onchain client with GeckoTerminal v2 fallback."""

    def __init__(self, settings: Settings, timeout_sec: float = 12.0) -> None:
        self.settings = settings
        self.timeout_sec = timeout_sec
        self._cache: dict[str, _CacheEntry] = {}
        self._lock = threading.Lock()

    def _cg_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "TailEdge/0.1 (+https://github.com/yaka612-jpg/tailedge)",
        }
        if self.settings.coingecko_api_key:
            if self.settings.coingecko_api_tier == "pro":
                headers["x-cg-pro-api-key"] = self.settings.coingecko_api_key
            elif self.settings.coingecko_api_tier == "demo":
                headers["x-cg-demo-api-key"] = self.settings.coingecko_api_key
        return headers

    def _fetch_json(self, url: str, headers: dict[str, str], label: str, ttl_sec: int = 60) -> Any:
        now = time.monotonic()
        with self._lock:
            entry = self._cache.get(url)
            if entry and entry.expires_at > now:
                return entry.value

        req = urllib.request.Request(url, headers=headers, method="GET")
        last_exc: DataSourceError | None = None
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec, context=_ssl_context()) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                last_exc = None
                break
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:260]
                last_exc = DataSourceError(f"HTTP {exc.code} on {label}: {detail}", status_code=exc.code)
                if exc.code == 429 and attempt == 0:
                    time.sleep(1.8)
                    continue
                raise last_exc from exc
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                raise DataSourceError(f"Request failed on {label}: {exc}") from exc
        if last_exc is not None:
            raise last_exc

        with self._lock:
            self._cache[url] = _CacheEntry(expires_at=now + ttl_sec, value=payload)
        return payload

    def get_onchain(
        self,
        subpath: str,
        params: dict[str, Any] | None = None,
        ttl_sec: int = 60,
    ) -> Any:
        """Query CoinGecko /onchain/... when key is configured, with GeckoTerminal v2 fallback."""
        qs = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
        suffix = f"?{qs}" if qs else ""

        if self.settings.coingecko_api_key:
            cg_url = f"{self.settings.coingecko_base_url}/onchain{subpath}{suffix}"
            try:
                return self._fetch_json(cg_url, self._cg_headers(), f"coingecko:/onchain{subpath}", ttl_sec=ttl_sec)
            except DataSourceError as exc:
                if exc.status_code not in (401, 403, 429):
                    raise

        gt_url = f"https://api.geckoterminal.com/api/v2{subpath}{suffix}"
        gt_headers = {
            "Accept": "application/json",
            "User-Agent": "TailEdge/0.1",
        }
        return self._fetch_json(gt_url, gt_headers, f"geckoterminal:{subpath}", ttl_sec=ttl_sec)

    def get_token_snapshot(self, mint_address: str) -> dict[str, Any]:
        """Return token price, metadata, and top Solana DEX pools (Raydium/Orca/Meteora)."""
        tok_resp = self.get_onchain(f"/networks/solana/tokens/{mint_address}", ttl_sec=45)
        t_attr = (tok_resp.get("data") or {}).get("attributes") or {}

        info_attr: dict[str, Any] = {}
        try:
            info_resp = self.get_onchain(f"/networks/solana/tokens/{mint_address}/info", ttl_sec=180)
            info_attr = (info_resp.get("data") or {}).get("attributes") or {}
        except DataSourceError:
            info_attr = {}

        pools_resp = self.get_onchain(
            f"/networks/solana/tokens/{mint_address}/pools",
            params={"page": 1},
            ttl_sec=60,
        )
        pools: list[dict[str, Any]] = []
        for item in (pools_resp.get("data") or [])[:10]:
            attr = item.get("attributes") or {}
            rels = item.get("relationships") or {}
            dex_id = ((rels.get("dex") or {}).get("data") or {}).get("id") or "solana-dex"
            name = str(attr.get("name") or "Pool")
            tvl = _to_float(attr.get("reserve_in_usd")) or 0.0
            vol24 = _to_float((attr.get("volume_usd") or {}).get("h24")) or 0.0
            fee_pct = _infer_fee_pct(name, dex_id)
            est_daily_fee_usd = vol24 * (fee_pct / 100.0)
            est_fee_apr_pct = ((est_daily_fee_usd * 365.0) / tvl * 100.0) if tvl > 0 else 0.0

            pools.append(
                {
                    "address": str(attr.get("address") or ""),
                    "name": name,
                    "dex": str(dex_id),
                    "tvl_usd": round(tvl, 2),
                    "volume_24h_usd": round(vol24, 2),
                    "turnover_ratio": round(vol24 / tvl, 3) if tvl > 0 else 0.0,
                    "fee_tier_pct": fee_pct,
                    "est_fee_apr_pct": round(min(est_fee_apr_pct, 9999.0), 2),
                    "pool_created_at": attr.get("pool_created_at"),
                    "price_usd": _to_float(attr.get("base_token_price_usd")),
                    "price_change_24h_pct": _to_float((attr.get("price_change_percentage") or {}).get("h24")),
                }
            )

        # Filter out obvious fake-TVL / near-zero-volume spam pools and prefer real active USDC/USDT/SOL pools
        def _pool_quality_key(p: dict[str, Any]) -> tuple[int, int, float]:
            name_u = p["name"].upper()
            is_spam_tvl = p["tvl_usd"] > 50_000_000 and p["volume_24h_usd"] < 50_000
            has_major_quote = any(q in name_u for q in ("USDC", "USDT", "SOL"))
            return (0 if is_spam_tvl else 1, 1 if has_major_quote else 0, p["volume_24h_usd"])

        pools.sort(key=_pool_quality_key, reverse=True)

        preset = PRESET_BY_MINT.get(mint_address)
        decimals = int(t_attr.get("decimals")) if t_attr.get("decimals") is not None else (preset["decimals"] if preset else 6)
        holders_top10 = _to_float(((info_attr.get("holders") or {}).get("distribution_percentage") or {}).get("top_10"))

        return {
            "mint": mint_address,
            "symbol": str(t_attr.get("symbol") or (preset["symbol"] if preset else "TOKEN")),
            "name": str(t_attr.get("name") or (preset["name"] if preset else "Solana Token")),
            "decimals": decimals,
            "price_usd": _to_float(t_attr.get("price_usd")),
            "fdv_usd": _to_float(t_attr.get("fdv_usd")),
            "market_cap_usd": _to_float(t_attr.get("market_cap_usd")),
            "volume_24h_usd": _to_float((t_attr.get("volume_usd") or {}).get("h24")),
            "total_reserve_usd": _to_float(t_attr.get("total_reserve_in_usd")),
            "gt_score": _to_float(info_attr.get("gt_score")),
            "top_10_holders_pct": holders_top10,
            "pools": pools,
        }

    def get_pool_ohlcv(
        self,
        pool_address: str,
        timeframe: str = "day",
        aggregate: int = 1,
        limit: int = 90,
    ) -> list[dict[str, float]]:
        """Fetch chronological OHLCV candles [{ts, open, high, low, close, volume}] for a Solana pool."""
        tf = timeframe if timeframe in {"day", "hour", "minute"} else "day"
        resp = self.get_onchain(
            f"/networks/solana/pools/{pool_address}/ohlcv/{tf}",
            params={"aggregate": aggregate, "limit": limit, "currency": "usd"},
            ttl_sec=300,
        )
        raw_list = (((resp.get("data") or {}).get("attributes") or {}).get("ohlcv_list")) or []
        candles: list[dict[str, float]] = []
        for row in raw_list:
            if not isinstance(row, list) or len(row) < 6:
                continue
            candles.append(
                {
                    "ts": float(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                }
            )
        # CoinGecko/GeckoTerminal returns newest-first; sort ascending for backtesting
        candles.sort(key=lambda c: c["ts"])
        return candles


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _infer_fee_pct(pool_name: str, dex_id: str) -> float:
    """Extract explicit fee tier (e.g. '0.05%', '0.25%', '1%') from pool name or default by DEX."""
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", pool_name)
    if match:
        val = float(match.group(1))
        if 0.001 <= val <= 5.0:
            return val
    low = dex_id.lower()
    if "orca" in low or "whirlpool" in low:
        return 0.30
    if "meteora" in low:
        return 0.20
    return 0.25
