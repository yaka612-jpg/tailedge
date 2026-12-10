# TailEdge — Solana DEX Strategy Backtester, Live Slippage Lab & CLMM LP Planner

> **Test Solana long-tail trading strategies and concentrated LP positions against real DEX pool OHLCV history, live Jupiter slippage, and impermanent loss — before risking capital.**

Built from scratch during the **Long Tail: Trading & Financial Markets with CoinGecko Data** hackathon (Dec 2026).

---

## Why TailEdge?

Traders and LPs on Solana constantly get burned by two hidden realities:
1. **Zero-slippage backtests lie:** A strategy that looks profitable on paper often turns negative once real Solana DEX fees and position-size slippage are included.
2. **Headline LP APRs hide Impermanent Loss:** A pool advertising 80% APR can underperform simple 50/50 HODL when price exits a tight concentrated range.

TailEdge puts **both** quantitative engines into one transparent, auditable workbench — where every assumption, fee, slippage cost, and on-chain risk flag is shown next to the numbers.

---

## Key Features

1. **DEX Strategy Backtester + Live Slippage Stress Test:**
   - Runs **EMA Crossover (7/21)**, **RSI Mean Reversion (32/68)**, and **Periodic DCA** against real Solana pool OHLCV history (`90d Daily`, `30d Daily`, `5d Hourly`).
   - Plots **Ideal (0-cost)** vs **Execution-Adjusted Net (Real Fee + Slippage)** vs **HODL Benchmark** side-by-side, showing exact **Execution Drag (\$ / %)**, **Max Drawdown**, **Sharpe Ratio**, **Win Rate**, and an exportable CSV trade log.
   - **Live Jupiter Slippage Ladder:** Measures real round-trip (`USDC → Token → USDC`) execution costs across `\$500`, `\$2,500`, `\$10,000`, and `\$50,000` trade sizes and lets you apply the measured bps directly to the backtester in one click.
2. **Cross-DEX LP Position Planner & CLMM Impermanent Loss Simulator:**
   - Compares **Raydium**, **Orca**, and **Meteora** pools for any Solana token (TVL, 24h Volume, Vol/TVL turnover, fee tier, estimated fee APR).
   - Simulates closed-form **Concentrated Liquidity (CLMM)** (`±10%`, `±25%`, `±50%`, or `Full Range`) candle-by-candle over real pool history — reporting **Time-in-Range %**, **Estimated Fee Income**, **Impermanent Loss (\$ & %)**, and **Net LP vs HODL 50/50**.
3. **Solana RPC Token-2022 Risk Audit & Paper Decision Log:**
   - Inspects every token mint on Solana Mainnet RPC (`getAccountInfo`) for active mint/freeze authorities and **Token-2022 extensions** (`transferFeeConfig`, `permanentDelegate`, `nonTransferable`).
   - Connects **Phantom** (optional) and saves strategy runs & simulated LP positions into a persistent SQLite **Paper Decision Log**.

---

## How Coingecko API is used

TailEdge's Python backend (`tailedge/coingecko.py`) queries CoinGecko Onchain API (`pro-api.coingecko.com/api/v3/onchain/...` with automatic GeckoTerminal v2 fallback if no key is configured):

1. **Token & Cross-DEX Pool Discovery (`/onchain/networks/solana/tokens/{mint}` & `/pools`):** Fetches live price, 24h volume, TVL, and top Raydium/Orca/Meteora pools with turnover and fee-APR metrics.
2. **Pool Historical OHLCV (`/onchain/networks/solana/pools/{pool}/ohlcv/{timeframe}`):** Supplies real historical DEX candles (including long-tail pools) for both the strategy backtester and the CLMM LP simulator.
3. **Token Holder & Security Metadata (`/onchain/networks/solana/tokens/{mint}/info`):** Surfaces top-10 holder concentration and GT score alongside Solana RPC checks.

Data provided by [CoinGecko API](https://www.coingecko.com/en/api/?utm_source=tailedge&utm_medium=referral). On-chain OHLCV & pool data powered by [GeckoTerminal](https://www.geckoterminal.com/?utm_source=tailedge&utm_medium=referral).

---

## How Solana is used

1. **Live Solana DEX Execution & Slippage Measurement (`tailedge/solana_exec.py`):** Queries live Jupiter Aggregator quotes across Solana DEX venues (Raydium CLMM, Orca Whirlpool, Meteora DLMM, etc.) for round-trip `USDC ↔ Token` swaps at multiple trade sizes.
2. **Direct Solana Mainnet RPC Mint Audit (`getAccountInfo`):** Inspects raw `spl-token` / `spl-token-2022` mint accounts to verify authority revocation and Token-2022 transfer-fee / permanent-delegate extensions.
3. **Phantom Wallet Integration (`static/app.js`):** Connects a user's Solana wallet to tag and track logged paper trading and paper LP plans.

---

## Quickstart (Zero External Dependencies)

TailEdge runs on **Python 3.9+ standard library** with no build step required.

```bash
git clone <your-repo-url>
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

### 1. Strategy Backtester (Ideal vs Execution-Adjusted Net) & Live Jupiter Slippage Ladder
![TailEdge Strategy Backtester and Live Jupiter Slippage Ladder](docs/screenshots/backtest_slippage.png)

### 2. Cross-DEX Pool Comparison & CLMM LP Fee vs Impermanent Loss Simulator
![TailEdge CLMM LP Position Planner and Impermanent Loss Simulator](docs/screenshots/lp_planner.png)

---

## One-Click Cloud Deployment (Render / Docker)

- **Render:** Connect this repository on [Render](https://render.com) — `render.yaml` runs `python3 server.py` on the free tier. Add `COINGECKO_API_KEY` and `COINGECKO_API_TIER=pro` in Environment Variables.
- **Docker:** `docker build -t tailedge . && docker run -p 8788:8788 tailedge`
