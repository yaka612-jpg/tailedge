"""Quantitative DEX strategy backtester with explicit slippage and fee-drag accounting."""

from __future__ import annotations

import math
from typing import Any


def compute_ema(values: list[float], period: int) -> list[float]:
    """Compute standard exponential moving average."""
    if not values:
        return []
    k = 2.0 / (period + 1)
    ema = [values[0]]
    for v in values[1:]:
        ema.append(v * k + ema[-1] * (1.0 - k))
    return ema


def compute_rsi(values: list[float], period: int = 14) -> list[float | None]:
    """Compute Wilder-smoothed RSI series."""
    n = len(values)
    if n == 0:
        return []
    out: list[float | None] = [None] * n
    if n <= period:
        return out

    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, period + 1):
        diff = values[i] - values[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))

    for i in range(period + 1, n):
        diff = values[i] - values[i - 1]
        gain = max(diff, 0.0)
        loss = max(-diff, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
    return out


def _max_drawdown_pct(curve: list[float]) -> float:
    if not curve:
        return 0.0
    peak = curve[0]
    max_dd = 0.0
    for val in curve:
        if val > peak:
            peak = val
        if peak > 0:
            dd = ((peak - val) / peak) * 100.0
            if dd > max_dd:
                max_dd = dd
    return round(max_dd, 2)


def _bar_returns(curve: list[float]) -> list[float]:
    rets: list[float] = []
    for i in range(1, len(curve)):
        prev = curve[i - 1]
        if prev > 0:
            rets.append((curve[i] - prev) / prev)
    return rets


def _sharpe_ratio(curve: list[float], periods_per_year: float = 365.0) -> float:
    rets = _bar_returns(curve)
    if len(rets) < 2:
        return 0.0
    mean_r = sum(rets) / len(rets)
    var = sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1)
    std = math.sqrt(var)
    if std == 0:
        return 0.0
    return round((mean_r / std) * math.sqrt(periods_per_year), 2)


def _quant_risk_metrics(
    curve: list[float],
    capital_usd: float,
    trade_returns: list[float],
    periods_per_year: float = 365.0,
) -> dict[str, float]:
    """Compute Sortino Ratio, 95% Historical VaR / CVaR (Expected Shortfall), and Half-Kelly sizing."""
    rets = _bar_returns(curve)
    if len(rets) < 2:
        return {
            "sortino_ratio": 0.0,
            "var_95_pct": 0.0,
            "var_95_usd": 0.0,
            "cvar_95_pct": 0.0,
            "cvar_95_usd": 0.0,
            "half_kelly_pct": 0.0,
        }

    mean_r = sum(rets) / len(rets)
    downside_sq = [min(0.0, r) ** 2 for r in rets]
    downside_dev = math.sqrt(sum(downside_sq) / len(rets))
    sortino = round((mean_r / downside_dev) * math.sqrt(periods_per_year), 2) if downside_dev > 0 else 0.0

    # Historical 95% VaR & CVaR (Expected Shortfall) on worst 5% of bars
    sorted_r = sorted(rets)
    tail_idx = max(0, int(math.floor(0.05 * len(sorted_r))))
    var_r = min(0.0, sorted_r[tail_idx])
    tail_slice = [r for r in sorted_r if r <= var_r] or [sorted_r[0]]
    cvar_r = min(0.0, sum(tail_slice) / len(tail_slice))

    # Half-Kelly optimal position sizing (capped conservatively at 50%)
    half_kelly_pct = 0.0
    wins = [r for r in trade_returns if r > 0]
    losses = [abs(r) for r in trade_returns if r < 0]
    if len(trade_returns) >= 2 and wins and losses:
        p = len(wins) / len(trade_returns)
        avg_w = sum(wins) / len(wins)
        avg_l = sum(losses) / len(losses)
        if avg_l > 0:
            kelly = p - ((1.0 - p) / (avg_w / avg_l))
            half_kelly_pct = max(0.0, min(50.0, (kelly / 2.0) * 100.0))
    else:
        var_r_all = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
        if var_r_all > 0 and mean_r > 0:
            kelly = mean_r / var_r_all
            half_kelly_pct = max(0.0, min(50.0, (kelly / 2.0) * 100.0))

    return {
        "sortino_ratio": sortino,
        "var_95_pct": round(abs(var_r) * 100.0, 2),
        "var_95_usd": round(capital_usd * abs(var_r), 2),
        "cvar_95_pct": round(abs(cvar_r) * 100.0, 2),
        "cvar_95_usd": round(capital_usd * abs(cvar_r), 2),
        "half_kelly_pct": round(half_kelly_pct, 1),
    }


def run_backtest(
    candles: list[dict[str, float]],
    strategy: str = "ema_cross",
    capital_usd: float = 1000.0,
    fee_bps: float = 25.0,
    slippage_bps: float = 35.0,
    fast_period: int = 7,
    slow_period: int = 21,
    rsi_buy: float = 32.0,
    rsi_sell: float = 68.0,
    dca_interval: int = 7,
    stop_loss_pct: float = 0.0,
    max_slippage_bps: float = 0.0,
) -> dict[str, Any]:
    """Run ideal (0-cost) vs execution-adjusted (fee + slippage) backtest on real pool OHLCV."""
    if len(candles) < 5:
        raise ValueError("Need at least 5 OHLCV candles to run a backtest.")
    if capital_usd <= 0:
        raise ValueError("capital_usd must be positive.")

    closes = [float(c["close"]) for c in candles]
    timestamps = [float(c["ts"]) for c in candles]
    n = len(closes)

    # Generate target signals: "BUY", "SELL", or None per candle
    signals: list[str | None] = [None] * n
    if strategy == "ema_cross":
        fast = compute_ema(closes, max(2, fast_period))
        slow = compute_ema(closes, max(fast_period + 1, slow_period))
        in_pos = False
        for i in range(1, n):
            if not in_pos and fast[i] > slow[i] and fast[i - 1] <= slow[i - 1]:
                signals[i] = "BUY"
                in_pos = True
            elif in_pos and fast[i] < slow[i] and fast[i - 1] >= slow[i - 1]:
                signals[i] = "SELL"
                in_pos = False
    elif strategy == "rsi_reversion":
        rsi = compute_rsi(closes, 14)
        in_pos = False
        for i in range(n):
            rv = rsi[i]
            if rv is None:
                continue
            if not in_pos and rv <= rsi_buy:
                signals[i] = "BUY"
                in_pos = True
            elif in_pos and rv >= rsi_sell:
                signals[i] = "SELL"
                in_pos = False
    elif strategy == "dca":
        step = max(1, dca_interval)
        for i in range(0, n, step):
            signals[i] = "DCA_BUY"
    else:
        raise ValueError(f"Unsupported strategy: {strategy}")

    cost_rate = max(0.0, (fee_bps + slippage_bps) / 10_000.0)
    fee_rate = max(0.0, fee_bps / 10_000.0)
    slip_rate = max(0.0, slippage_bps / 10_000.0)

    # Track Ideal (0-cost) vs Net (fee + slippage) portfolios + HODL benchmark
    ideal_cash = capital_usd
    ideal_qty = 0.0
    net_cash = capital_usd
    net_qty = 0.0
    hodl_qty = capital_usd / closes[0]

    dca_buys = max(1, sum(1 for s in signals if s == "DCA_BUY"))
    dca_slice = capital_usd / dca_buys

    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, float]] = []
    total_fee_usd = 0.0
    total_slippage_usd = 0.0
    closed_trades = 0
    winning_trades = 0
    stop_loss_triggers = 0
    trade_returns: list[float] = []
    last_entry_net_price = 0.0
    last_entry_market_price = 0.0
    sl_frac = max(0.0, stop_loss_pct / 100.0)

    for i in range(n):
        price = closes[i]
        low_price = float(candles[i].get("low", price))
        ts = timestamps[i]
        sig = signals[i]

        # Active Stop-Loss guardrail check before regular signal
        if sl_frac > 0.0 and net_qty > 0 and last_entry_market_price > 0:
            stop_level = last_entry_market_price * (1.0 - sl_frac)
            if low_price <= stop_level:
                exit_mkt = min(price, stop_level)
                ideal_cash = ideal_qty * exit_mkt
                ideal_qty = 0.0

                gross_out = net_qty * exit_mkt
                slip_usd = gross_out * slip_rate
                fill_price = exit_mkt * (1.0 - slip_rate)
                after_slip = net_qty * fill_price
                fee_usd = after_slip * fee_rate
                total_fee_usd += fee_usd
                total_slippage_usd += slip_usd
                net_cash = after_slip - fee_usd
                net_qty = 0.0
                closed_trades += 1
                stop_loss_triggers += 1
                if last_entry_net_price > 0:
                    trade_returns.append((fill_price - last_entry_net_price) / last_entry_net_price)
                trades.append(
                    {
                        "ts": ts,
                        "side": "STOP_LOSS",
                        "market_price": round(exit_mkt, 8),
                        "fill_price": round(fill_price, 8),
                        "fee_usd": round(fee_usd, 4),
                        "slippage_usd": round(slip_usd, 4),
                        "equity_after_usd": round(net_cash, 2),
                    }
                )
                sig = None

        if sig == "BUY" and net_cash > 0:
            # Ideal buy
            ideal_qty = ideal_cash / price
            ideal_cash = 0.0

            # Net buy (worse fill price + fee)
            fee_usd = net_cash * fee_rate
            slip_usd = net_cash * slip_rate
            total_fee_usd += fee_usd
            total_slippage_usd += slip_usd
            fill_price = price * (1.0 + slip_rate)
            net_qty = (net_cash - fee_usd) / fill_price
            net_cash = 0.0
            last_entry_net_price = fill_price
            last_entry_market_price = price
            trades.append(
                {
                    "ts": ts,
                    "side": "BUY",
                    "market_price": round(price, 8),
                    "fill_price": round(fill_price, 8),
                    "fee_usd": round(fee_usd, 4),
                    "slippage_usd": round(slip_usd, 4),
                    "equity_after_usd": round(net_qty * price, 2),
                }
            )
        elif sig == "SELL" and net_qty > 0:
            # Ideal sell
            ideal_cash = ideal_qty * price
            ideal_qty = 0.0

            # Net sell
            gross_out = net_qty * price
            slip_usd = gross_out * slip_rate
            fill_price = price * (1.0 - slip_rate)
            after_slip = net_qty * fill_price
            fee_usd = after_slip * fee_rate
            total_fee_usd += fee_usd
            total_slippage_usd += slip_usd
            net_cash = after_slip - fee_usd
            net_qty = 0.0

            closed_trades += 1
            if last_entry_net_price > 0:
                trade_returns.append((fill_price - last_entry_net_price) / last_entry_net_price)
            if fill_price > last_entry_net_price:
                winning_trades += 1

            trades.append(
                {
                    "ts": ts,
                    "side": "SELL",
                    "market_price": round(price, 8),
                    "fill_price": round(fill_price, 8),
                    "fee_usd": round(fee_usd, 4),
                    "slippage_usd": round(slip_usd, 4),
                    "equity_after_usd": round(net_cash, 2),
                }
            )
        elif sig == "DCA_BUY" and net_cash > 0.01:
            spend_ideal = min(ideal_cash, dca_slice)
            ideal_qty += spend_ideal / price
            ideal_cash -= spend_ideal

            spend_net = min(net_cash, dca_slice)
            fee_usd = spend_net * fee_rate
            slip_usd = spend_net * slip_rate
            total_fee_usd += fee_usd
            total_slippage_usd += slip_usd
            fill_price = price * (1.0 + slip_rate)
            net_qty += (spend_net - fee_usd) / fill_price
            net_cash -= spend_net
            trades.append(
                {
                    "ts": ts,
                    "side": "DCA_BUY",
                    "market_price": round(price, 8),
                    "fill_price": round(fill_price, 8),
                    "fee_usd": round(fee_usd, 4),
                    "slippage_usd": round(slip_usd, 4),
                    "equity_after_usd": round(net_cash + net_qty * price, 2),
                }
            )

        ideal_eq = ideal_cash + ideal_qty * price
        net_eq = net_cash + net_qty * price
        hodl_eq = hodl_qty * price
        equity_curve.append(
            {
                "ts": ts,
                "close": round(price, 8),
                "ideal_equity": round(ideal_eq, 2),
                "net_equity": round(net_eq, 2),
                "hodl_equity": round(hodl_eq, 2),
            }
        )

    final_ideal = equity_curve[-1]["ideal_equity"]
    final_net = equity_curve[-1]["net_equity"]
    final_hodl = equity_curve[-1]["hodl_equity"]

    ideal_ret = ((final_ideal - capital_usd) / capital_usd) * 100.0
    net_ret = ((final_net - capital_usd) / capital_usd) * 100.0
    hodl_ret = ((final_hodl - capital_usd) / capital_usd) * 100.0
    drag_usd = round(final_ideal - final_net, 2)
    drag_pct = round(ideal_ret - net_ret, 2)

    net_series = [pt["net_equity"] for pt in equity_curve]
    win_rate = round((winning_trades / closed_trades) * 100.0, 1) if closed_trades > 0 else None
    slippage_guard_breached = max_slippage_bps > 0 and slippage_bps > max_slippage_bps
    risk_metrics = _quant_risk_metrics(net_series, capital_usd, trade_returns)

    return {
        "strategy": strategy,
        "candles_used": n,
        "assumptions": {
            "capital_usd": round(capital_usd, 2),
            "fee_bps": fee_bps,
            "slippage_bps": slippage_bps,
            "stop_loss_pct": stop_loss_pct,
            "max_slippage_bps": max_slippage_bps,
            "total_one_way_cost_bps": round(cost_rate * 10_000.0, 2),
            "fast_period": fast_period,
            "slow_period": slow_period,
            "rsi_buy": rsi_buy,
            "rsi_sell": rsi_sell,
            "dca_interval": dca_interval,
        },
        "summary": {
            "final_ideal_usd": final_ideal,
            "final_net_usd": final_net,
            "final_hodl_usd": final_hodl,
            "ideal_return_pct": round(ideal_ret, 2),
            "net_return_pct": round(net_ret, 2),
            "hodl_return_pct": round(hodl_ret, 2),
            "alpha_vs_hodl_pct": round(net_ret - hodl_ret, 2),
            "execution_drag_usd": drag_usd,
            "execution_drag_pct": drag_pct,
            "total_fee_usd": round(total_fee_usd, 2),
            "total_slippage_usd": round(total_slippage_usd, 2),
            "max_drawdown_pct": _max_drawdown_pct(net_series),
            "sharpe_ratio": _sharpe_ratio(net_series),
            "sortino_ratio": risk_metrics["sortino_ratio"],
            "var_95_pct": risk_metrics["var_95_pct"],
            "var_95_usd": risk_metrics["var_95_usd"],
            "cvar_95_pct": risk_metrics["cvar_95_pct"],
            "cvar_95_usd": risk_metrics["cvar_95_usd"],
            "half_kelly_pct": risk_metrics["half_kelly_pct"],
            "num_trades": len(trades),
            "closed_round_trips": closed_trades,
            "stop_loss_triggers": stop_loss_triggers,
            "slippage_guard_breached": slippage_guard_breached,
            "win_rate_pct": win_rate,
        },
        "equity_curve": equity_curve,
        "trades": trades[-60:],
    }
