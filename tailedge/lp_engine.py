"""Concentrated Liquidity (CLMM) LP Position Planner & Impermanent Loss simulator."""

from __future__ import annotations

import math
from typing import Any


def simulate_lp_position(
    candles: list[dict[str, float]],
    capital_usd: float = 1000.0,
    range_pct: float = 25.0,
    fee_tier_pct: float = 0.25,
    pool_tvl_usd: float = 1_000_000.0,
) -> dict[str, Any]:
    """Simulate a Solana CLMM (Raydium/Orca/Meteora) or Full-Range LP position over real OHLCV.

    Uses closed-form Uniswap-v3 / CLMM inventory formulas:
      - For full range (range_pct <= 0): V_lp(P) = capital_usd * sqrt(P / P0)
      - For bounded range [Pa, Pb] around P0:
          L = capital_usd / ((sqrt(P0) - sqrt(Pa)) + P0 * (1/sqrt(P0) - 1/sqrt(Pb)))
          x(P), y(P) piecewise on P <= Pa, Pa < P < Pb, P >= Pb.
    """
    if len(candles) < 2:
        raise ValueError("Need at least 2 OHLCV candles to simulate an LP position.")
    if capital_usd <= 0:
        raise ValueError("capital_usd must be positive.")

    p0 = float(candles[0]["close"])
    if p0 <= 0:
        raise ValueError("Initial candle price must be positive.")

    is_full_range = range_pct <= 0 or range_pct >= 99.0
    if is_full_range:
        pa = 0.0
        pb = math.inf
        # Classic 50/50 constant-product pool
        x0 = (capital_usd * 0.5) / p0
        y0 = capital_usd * 0.5
        liquidity_l = math.sqrt(x0 * y0)
        conc_multiplier = 1.0
    else:
        frac = min(0.95, max(0.02, range_pct / 100.0))
        pa = p0 * (1.0 - frac)
        pb = p0 * (1.0 + frac)
        sqrt_p0 = math.sqrt(p0)
        sqrt_pa = math.sqrt(pa)
        sqrt_pb = math.sqrt(pb)
        denom = (sqrt_p0 - sqrt_pa) + p0 * ((1.0 / sqrt_p0) - (1.0 / sqrt_pb))
        liquidity_l = capital_usd / denom
        x0 = liquidity_l * ((1.0 / sqrt_p0) - (1.0 / sqrt_pb))
        y0 = liquidity_l * (sqrt_p0 - sqrt_pa)
        # Theoretical fee concentration boost vs full-range, capped conservatively at 6x
        raw_boost = 1.0 / max(0.05, 1.0 - math.sqrt(pa / pb))
        conc_multiplier = min(6.0, max(1.0, raw_boost * 0.55))

    effective_tvl = max(pool_tvl_usd, capital_usd * 10.0, 25_000.0)
    fee_rate = max(0.0, fee_tier_pct / 100.0)

    cum_fees = 0.0
    in_range_count = 0
    series: list[dict[str, Any]] = []

    for c in candles:
        pt = float(c["close"])
        vol_usd = max(0.0, float(c.get("volume") or 0.0))
        ts = float(c["ts"])

        if is_full_range:
            in_range = True
            v_lp = capital_usd * math.sqrt(pt / p0)
        else:
            in_range = pa <= pt <= pb
            if pt <= pa:
                xt = liquidity_l * ((1.0 / math.sqrt(pa)) - (1.0 / math.sqrt(pb)))
                yt = 0.0
            elif pt >= pb:
                xt = 0.0
                yt = liquidity_l * (math.sqrt(pb) - math.sqrt(pa))
            else:
                sqrt_pt = math.sqrt(pt)
                xt = liquidity_l * ((1.0 / sqrt_pt) - (1.0 / math.sqrt(pb)))
                yt = liquidity_l * (sqrt_pt - math.sqrt(pa))
            v_lp = xt * pt + yt

        if in_range:
            in_range_count += 1
            # Conservative share of pool fees earned during this candle
            share = min(0.25, (capital_usd / effective_tvl) * conc_multiplier)
            cum_fees += vol_usd * fee_rate * share

        v_hodl_init = x0 * pt + y0
        v_hodl_5050 = (capital_usd * 0.5) * (pt / p0) + (capital_usd * 0.5)
        il_usd = v_lp - v_hodl_init  # <= 0
        net_lp = v_lp + cum_fees

        series.append(
            {
                "ts": ts,
                "price": round(pt, 8),
                "lp_net_value": round(net_lp, 2),
                "lp_ex_fees_value": round(v_lp, 2),
                "hodl_5050_value": round(v_hodl_5050, 2),
                "il_usd": round(il_usd, 2),
                "cum_fees_usd": round(cum_fees, 2),
                "in_range": in_range,
            }
        )

    last = series[-1]
    exit_price = last["price"]
    v_hodl_init_final = x0 * exit_price + y0
    v_hodl_100_token = capital_usd * (exit_price / p0)
    il_pct = (last["il_usd"] / v_hodl_init_final) * 100.0 if v_hodl_init_final > 0 else 0.0
    net_ret_pct = ((last["lp_net_value"] - capital_usd) / capital_usd) * 100.0
    time_in_range_pct = round((in_range_count / len(candles)) * 100.0, 1)

    if is_full_range:
        range_status = "full_range_active"
    elif exit_price < pa:
        range_status = "below_range_100pct_token"
    elif exit_price > pb:
        range_status = "above_range_100pct_usdc"
    else:
        range_status = "in_range"

    # Break-even average volume per active candle needed for fee income to offset IL
    share_cap = min(0.25, (capital_usd / effective_tvl) * conc_multiplier)
    denom_be = max(1e-9, in_range_count * fee_rate * share_cap)
    break_even_vol = round(abs(last["il_usd"]) / denom_be, 2) if abs(last["il_usd"]) > 0 and in_range_count > 0 else 0.0

    return {
        "assumptions": {
            "capital_usd": round(capital_usd, 2),
            "range_pct": 0.0 if is_full_range else range_pct,
            "is_full_range": is_full_range,
            "fee_tier_pct": fee_tier_pct,
            "pool_tvl_usd": round(effective_tvl, 2),
            "concentration_multiplier": round(conc_multiplier, 2),
            "candles_used": len(candles),
        },
        "summary": {
            "entry_price_usd": round(p0, 8),
            "exit_price_usd": round(exit_price, 8),
            "range_low_usd": 0.0 if is_full_range else round(pa, 8),
            "range_high_usd": None if is_full_range else round(pb, 8),
            "range_status": range_status,
            "time_in_range_pct": time_in_range_pct,
            "lp_value_ex_fees_usd": last["lp_ex_fees_value"],
            "cumulative_fees_usd": last["cum_fees_usd"],
            "net_lp_value_usd": last["lp_net_value"],
            "net_lp_return_pct": round(net_ret_pct, 2),
            "impermanent_loss_usd": last["il_usd"],
            "impermanent_loss_pct": round(il_pct, 2),
            "hodl_5050_value_usd": last["hodl_5050_value"],
            "hodl_100_token_value_usd": round(v_hodl_100_token, 2),
            "lp_vs_hodl_5050_usd": round(last["lp_net_value"] - last["hodl_5050_value"], 2),
            "fees_offset_il": last["cum_fees_usd"] >= abs(last["il_usd"]),
            "break_even_candle_volume_usd": break_even_vol,
        },
        "series": series,
    }


def optimize_lp_range(
    candles: list[dict[str, float]],
    capital_usd: float = 1000.0,
    fee_tier_pct: float = 0.25,
    pool_tvl_usd: float = 1_000_000.0,
) -> dict[str, Any]:
    """Grid-search 7 CLMM widths on real OHLCV to find the optimal Fee-vs-IL frontier."""
    candidates = [5.0, 10.0, 15.0, 25.0, 35.0, 50.0, 0.0]
    frontier: list[dict[str, Any]] = []
    for rng in candidates:
        sim = simulate_lp_position(
            candles=candles,
            capital_usd=capital_usd,
            range_pct=rng,
            fee_tier_pct=fee_tier_pct,
            pool_tvl_usd=pool_tvl_usd,
        )
        s = sim["summary"]
        frontier.append(
            {
                "range_pct": rng,
                "label": "Full Range" if rng == 0.0 else f"±{int(rng)}%",
                "time_in_range_pct": s["time_in_range_pct"],
                "cumulative_fees_usd": s["cumulative_fees_usd"],
                "impermanent_loss_usd": s["impermanent_loss_usd"],
                "net_lp_value_usd": s["net_lp_value_usd"],
                "net_lp_return_pct": s["net_lp_return_pct"],
                "lp_vs_hodl_5050_usd": s["lp_vs_hodl_5050_usd"],
                "fees_offset_il": s["fees_offset_il"],
            }
        )
    best = max(frontier, key=lambda r: r["net_lp_value_usd"])
    return {
        "optimal_range_pct": best["range_pct"],
        "optimal_label": best["label"],
        "optimal_net_return_pct": best["net_lp_return_pct"],
        "frontier": frontier,
    }
