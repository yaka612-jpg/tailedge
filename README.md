# TailEdge — Execution-Aware Solana Quant Backtester & CLMM LP Optimizer

- **Demo Video (1080p Full-HD Walkthrough):** https://youtu.be/31mlmL9j5mQ

> **Test Solana long-tail trading strategies and concentrated LP positions against real CoinGecko DEX pool OHLCV, live Jupiter slippage, institutional risk math (VaR/CVaR, Sortino, Half-Kelly), and impermanent loss — before risking capital.**

- **Live App:** https://tailedge.onrender.com
- **Track:** Long Tail: Trading & Financial Markets with CoinGecko Data (Superteam Earn × CoinGecko, Dec 2026)

---

## Why TailEdge?

Traders and LPs on Solana constantly get burned by three hidden realities:
1. **Zero-slippage backtests lie:** A strategy that looks profitable on paper often turns negative once real Solana DEX fees and position-size slippage are included.
2. **Headline LP APRs hide Impermanent Loss:** A pool advertising 80% APR can underperform simple 50/50 HODL when price exits a tight concentrated range — and guessing range width leaves money on the table.
3. **Tail risk destroys unguarded sizing:** Long-tail Solana tokens experience violent drawdowns where naive sizing or missing stop-loss / slippage guardrails wipe out accounts.

TailEdge puts **execution-aware backtesting**, **institutional risk analytics**, and **CLMM optimal range optimization** into one dark quant terminal — where every assumption, fee, slippage cost, and on-chain risk flag is transparent and auditable.

---

## Key Features

### 1. 1-Click Quant Scenarios & Multi-Asset Presets
- Launch pre-configured stress tests in a single click:
  - **BONK `$10k` Slippage Stress** — live Jupiter slippage guardrail breach + Ideal vs Execution-Adjusted drag.
  - **BOME Crash + Stop-Loss** — high-drawdown stress test with configurable stop-loss protection.
  - **Optimal LP Frontier** — 7-width CLMM range grid-search with 1-click Auto-Apply.
- Supports **any Solana token mint** plus curated presets spanning Majors (`SOL`), DeFi (`JUP`, `ORCA`, `RAY`), Infra (`PYTH`), Long-Tail (`BONK`, `WIF`), **Solana RWA (`USDY`)**, and **Drawdown Stress (`BOME`)**.

### 2. Execution-Adjusted Strategy Backtester & Institutional Risk Engine
- Runs **EMA Crossover (7/21)**, **RSI Mean Reversion (32/68)**, and **Periodic DCA** against real Solana pool OHLCV history (`90d Daily`, `30d Daily`, `5d Hourly`).
- Plots **Ideal (0-cost)** vs **Execution-Adjusted Net (Real Fee + Slippage)** vs **HODL Benchmark** side-by-side, showing exact **Execution Drag ($ / %)** and **Alpha vs HODL**.
- **Institutional Risk Metrics:** Computes **Sortino Ratio** (downside deviation), **Sharpe Ratio**, **95% Historical VaR & CVaR** (Expected Shortfall per bar), **Half-Kelly Optimal Position Sizing** (capped at 50%), **Max Drawdown**, and **Win Rate**.
- **Execution Guardrails:** Configurable **Stop-Loss (%)** and **Max Slippage Cap (bps)** — automatically flags when live Jupiter slippage breaches your execution threshold.
- **Live Jupiter Slippage Ladder & Almgren-Chriss (2001) Optimal TWAP Execution:** Measures real round-trip (`USDC → Token → USDC`) execution costs across `$500`–`$50,000`, fits a power-law market-impact curve, and computes both the **Optimal TWAP Split** and the **Almgren-Chriss Volatility-Adjusted Execution Schedule** (minimizing Impact Cost + Timing Volatility Risk).

### 3. CLMM Impermanent Loss Simulator & 7-Width Optimal Range Frontier
- Simulates closed-form **Concentrated Liquidity (CLMM)** positions candle-by-candle over real pool history — reporting **Net LP Value**, **Estimated Fee Income**, **Impermanent Loss ($ & %)**, **Time-in-Range %**, **LP vs HODL 50/50**, **Break-Even Volume / Bar**, and a clear **Fee vs IL Verdict**.
- **CLMM Optimal Range Frontier & Brownian First-Passage 7-Day Survival Probability:** Automatically grid-searches 7 range widths (`±5%` to `Full Range`) on real CoinGecko OHLCV and computes each width's **forward 7-day in-range survival probability** ($P(\tau_{\text{exit}} > 7\text{d})$ via the double-barrier reflection principle), with a **1-click `✨ Auto-Apply Optimal Range`** button.

### 4. Solana RPC Token-2022 Risk Audit & Paper Decision Log
- Inspects every token mint on Solana Mainnet RPC (`getAccountInfo`) for active mint/freeze authorities and **Token-2022 extensions** (`transferFeeConfig`, `permanentDelegate`, `nonTransferable`).
- Connects **Phantom** (non-custodial, optional) and persists strategy runs & simulated LP plans in a local SQLite **Paper Decision Log** with CSV trade log export.

---

## How CoinGecko API is Used

TailEdge's Python backend (`tailedge/coingecko.py`) queries the CoinGecko Pro Onchain API (`pro-api.coingecko.com/api/v3/onchain/...` with automatic GeckoTerminal v2 fallback if no key is configured):

1. **Token & Cross-DEX Pool Discovery (`/onchain/networks/solana/tokens/{mint}` & `/pools`):** Fetches live price, 24h volume, TVL, and ranks active Raydium/Orca/Meteora pools while filtering zero-volume spam-TVL decoy pools.
2. **Pool Historical OHLCV (`/onchain/networks/solana/pools/{pool}/ohlcv/{timeframe}`):** Supplies real historical DEX candles (including long-tail pools) for the strategy backtester, institutional risk engine, and 7-width CLMM Optimal Range Frontier.
3. **Token Holder & Security Metadata (`/onchain/networks/solana/tokens/{mint}/info`):** Surfaces top-10 holder concentration and GT score alongside Solana RPC mint checks.

Data provided by [CoinGecko API](https://www.coingecko.com/en/api/?utm_source=tailedge&utm_medium=referral). On-chain OHLCV & pool data powered by [GeckoTerminal](https://www.geckoterminal.com/?utm_source=tailedge&utm_medium=referral).

---

## How Solana is Used

1. **Live Solana DEX Execution & Slippage Measurement (`tailedge/solana_exec.py`):** Queries live Jupiter Aggregator quotes across Solana DEX venues (Meteora DLMM, Orca Whirlpool, Raydium CLMM, etc.) for round-trip `USDC ↔ Token` swaps from `$500` to `$50,000`.
2. **Direct Solana Mainnet RPC Mint Audit (`getAccountInfo`):** Inspects raw `spl-token` / `spl-token-2022` mint accounts to verify authority revocation and Token-2022 transfer-fee / permanent-delegate extensions.
3. **Phantom Wallet Integration (`static/app.js`):** Non-custodial wallet connection to tag and track logged paper trading and LP plans.

---

## Quickstart (Zero External Dependencies)

TailEdge runs on **Python 3.9+ standard library** with no build step required.

```bash
git clone https://github.com/yaka612-jpg/tailedge.git
cd tailedge
cp .env.example .env
# Optional: add COINGECKO_API_KEY and COINGECKO_API_TIER=pro
python3 server.py
```

Open **http://127.0.0.1:8788** in your browser.

### Run the Test Suite

```bash
python3 -m unittest discover -s tests -v
```

---

## Screenshots

### 1. Execution-Adjusted Backtester, Institutional Risk Metrics & Live Jupiter Slippage Ladder
![TailEdge Strategy Backtester and Live Jupiter Slippage Ladder](docs/screenshots/backtest_slippage.png)

### 2. CLMM Fee vs Impermanent Loss Simulator & 7-Width Optimal Range Frontier
![TailEdge CLMM LP Position Planner and Optimal Range Frontier](docs/screenshots/lp_planner.png)

---

## One-Click Cloud Deployment (Render / Docker)

- **Render:** Connect this repository on [Render](https://render.com) — `render.yaml` runs `python3 server.py` on the free tier. Add `COINGECKO_API_KEY` and `COINGECKO_API_TIER=pro` in Environment Variables.
- **Docker:** `docker build -t tailedge . && docker run -p 8788:8788 tailedge`
