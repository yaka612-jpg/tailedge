const state = {
  presets: [],
  activeMint: null,
  tokenData: null,
  rpcRisk: null,
  selectedPool: null,
  lastBacktest: null,
  lastLp: null,
  walletAddress: null,
};

const $ = (id) => document.getElementById(id);

function showNotice(msg, kind = "") {
  const el = $("globalNotice");
  if (!msg) {
    el.classList.add("hidden");
    return;
  }
  el.textContent = msg;
  el.className = `notice ${kind}`;
  el.classList.remove("hidden");
}

async function apiJson(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function fmtUsd(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  if (Math.abs(n) >= 1e9) return `$${(n / 1e9).toFixed(2)}B`;
  if (Math.abs(n) >= 1e6) return `$${(n / 1e6).toFixed(2)}M`;
  if (Math.abs(n) >= 1e3) return `$${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  if (Math.abs(n) < 0.01 && n !== 0) return `$${n.toPrecision(4)}`;
  return `$${n.toFixed(2)}`;
}

function fmtPct(v) {
  if (v === null || v === undefined) return "—";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function switchTab(name) {
  $("viewBacktest").classList.toggle("hidden", name !== "backtest");
  $("viewLp").classList.toggle("hidden", name !== "lp");
  $("viewPaper").classList.toggle("hidden", name !== "paper");
  $("tabBacktest").classList.toggle("active", name === "backtest");
  $("tabLp").classList.toggle("active", name === "lp");
  $("tabPaper").classList.toggle("active", name === "paper");
  if (name === "lp" && state.selectedPool && !state.lastLp) runLpSimulation();
  if (name === "paper") loadPaperPositions();
}

function renderTokenPills() {
  const box = $("tokenPills");
  box.innerHTML = "";
  for (const tok of state.presets) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pill ${state.activeMint === tok.mint ? "active" : ""}`;
    btn.textContent = `${tok.symbol} · ${tok.category}`;
    btn.addEventListener("click", () => {
      $("customMintInput").value = "";
      loadToken(tok.mint);
    });
    box.appendChild(btn);
  }
}

function renderPools() {
  const pools = state.tokenData?.pools || [];
  const sel = $("poolSelect");
  sel.innerHTML = "";
  const tbody = $("lpPoolsBody");
  tbody.innerHTML = "";

  for (const p of pools) {
    const opt = document.createElement("option");
    opt.value = p.address;
    opt.textContent = `${p.name} (${p.dex}) — TVL ${fmtUsd(p.tvl_usd)} · Fee ${p.fee_tier_pct}%`;
    sel.appendChild(opt);

    const tr = document.createElement("tr");
    tr.className = `clickable ${state.selectedPool?.address === p.address ? "selected-row" : ""}`;
    tr.innerHTML = `
      <td><strong>${escapeHtml(p.name)}</strong></td>
      <td>${escapeHtml(p.dex)}</td>
      <td>${fmtUsd(p.tvl_usd)}</td>
      <td>${fmtUsd(p.volume_24h_usd)}</td>
      <td>${p.turnover_ratio}x</td>
      <td>${p.fee_tier_pct}%</td>
      <td class="pos">${p.est_fee_apr_pct}%</td>
    `;
    tr.addEventListener("click", () => {
      selectPool(p);
      runLpSimulation();
    });
    tbody.appendChild(tr);
  }

  if (state.selectedPool) sel.value = state.selectedPool.address;
}

function selectPool(pool) {
  state.selectedPool = pool;
  state.lastLp = null;
  $("kpiTvl").textContent = pool ? fmtUsd(pool.tvl_usd) : "—";
  if (pool) {
    $("btFeeBps").value = String(Math.round(pool.fee_tier_pct * 100));
    $("lpFeeTier").value = String(pool.fee_tier_pct);
  }
  renderPools();
}

async function loadToken(mint) {
  state.activeMint = mint;
  renderTokenPills();
  showNotice("Loading live CoinGecko pool snapshot & Solana RPC mint audit...");
  try {
    const res = await apiJson(`/api/token?mint=${encodeURIComponent(mint)}`);
    state.tokenData = res.token;
    state.rpcRisk = res.rpc_risk;

    $("kpiPrice").textContent = fmtUsd(res.token.price_usd);
    $("kpiVol").textContent = fmtUsd(res.token.volume_24h_usd);
    $("kpiHolders").textContent =
      res.token.top_10_holders_pct !== null ? `${res.token.top_10_holders_pct.toFixed(1)}%` : "N/A";
    $("kpiProgram").textContent = res.rpc_risk?.token_program || "unknown";

    const badges = $("rpcRiskBadges");
    badges.innerHTML = "";
    const flags = res.rpc_risk?.risk_flags || [];
    if (res.rpc_risk?.rpc_verified) {
      const b = document.createElement("span");
      b.className = flags.length ? "tag warn" : "tag";
      b.textContent = flags.length ? `${flags.length} RPC Risk Flag(s)` : "Solana RPC Clean";
      badges.appendChild(b);
    }
    $("rpcFlagsBox").textContent = flags.length
      ? `On-chain RPC Risk Flags: ${flags.join(" • ")}`
      : "Solana RPC Verified: No active mint/freeze or Token-2022 transfer-fee flags.";

    const firstPool = (res.token.pools || [])[0] || null;
    selectPool(firstPool);
    showNotice("");

    await Promise.all([
      firstPool ? runBacktest() : Promise.resolve(),
      loadSlippageLadder(),
    ]);
  } catch (err) {
    showNotice(`Failed to load token: ${err.message}`, "error");
  }
}

async function loadSlippageLadder() {
  if (!state.activeMint) return;
  const tbody = $("ladderBody");
  tbody.innerHTML = `<tr><td colspan="4" class="muted">Querying live Jupiter quotes...</td></tr>`;
  try {
    const res = await apiJson(`/api/slippage-ladder?mint=${encodeURIComponent(state.activeMint)}`);
    tbody.innerHTML = "";
    for (const row of res.ladder || []) {
      const tr = document.createElement("tr");
      tr.className = "clickable";
      const costTxt = row.round_trip_cost_pct !== null ? `${row.round_trip_cost_pct}%` : "No route";
      const bpsTxt = row.one_way_slippage_bps !== null ? `${row.one_way_slippage_bps}` : "—";
      const cls = row.round_trip_cost_pct > 2 ? "neg" : row.round_trip_cost_pct > 0.5 ? "warn-ink" : "pos";
      tr.innerHTML = `
        <td><strong>${fmtUsd(row.size_usd)}</strong></td>
        <td class="${cls}">${costTxt}</td>
        <td>${bpsTxt}</td>
        <td class="muted">${escapeHtml((row.routes || []).join(", ") || "—")}</td>
      `;
      tr.addEventListener("click", () => {
        if (row.one_way_slippage_bps !== null) {
          $("btCapital").value = String(row.size_usd);
          $("btSlipBps").value = String(row.one_way_slippage_bps);
          runBacktest();
          showNotice(`Applied live Jupiter slippage (${row.one_way_slippage_bps} bps one-way) for ${fmtUsd(row.size_usd)} size.`, "success");
        }
      });
      tbody.appendChild(tr);
    }

    const twapBox = $("twapPlanBox");
    const twap = res.twap_plan;
    if (twapBox && twap && twap.available) {
      twapBox.classList.remove("hidden");
      const ac = twap.almgren_chriss || null;
      const singleBps = Number(twap.single_shot_bps ?? twap.single_one_way_bps ?? 0);
      const savedBps = Math.max(0, singleBps - Number(twap.split_one_way_bps || 0)).toFixed(1);
      $("twapPlanText").innerHTML =
        `Break <strong>${fmtUsd(twap.target_size_usd)}</strong> into <strong>${twap.num_chunks} smaller orders</strong> to drop slippage from <strong>${singleBps} bps → ${twap.split_one_way_bps} bps</strong> (saves ~${savedBps} bps/trade).` +
        (ac?.summary ? `<div style="margin-top:4px;font-size:0.76rem;color:#93c5fd;">Quant schedule: ${escapeHtml(ac.summary)}</div>` : "");
      const barsEl = $("acBarsWrap");
      if (barsEl) {
        const weights = (ac && Array.isArray(ac.slice_weights_pct) && ac.slice_weights_pct.length)
          ? ac.slice_weights_pct
          : Array.from({ length: Math.min(4, twap.num_chunks || 3) }, () => Math.round(100 / Math.min(4, twap.num_chunks || 3)));
        barsEl.innerHTML = weights.slice(0, 4).map((w, i) =>
          `<div class="ac-bar-item" style="flex:${Math.max(15, Number(w))};">Order ${i + 1}<br>${Number(w).toFixed(0)}%</div>`
        ).join("");
      }
      const btn = $("applyTwapBtn");
      btn.onclick = () => {
        $("btCapital").value = String(twap.target_size_usd);
        $("btSlipBps").value = String(twap.split_one_way_bps);
        runBacktest();
        showNotice(`Applied Smart Order Split (${twap.num_chunks} × ${fmtUsd(twap.optimal_chunk_usd)} → ${twap.split_one_way_bps} bps).`, "success");
      };
    } else if (twapBox) {
      twapBox.classList.add("hidden");
    }
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="4" class="neg">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function runBacktest() {
  if (!state.selectedPool) return;
  const [tf, lim] = $("btTimeframe").value.split(":");
  const qs = new URLSearchParams({
    pool: state.selectedPool.address,
    strategy: $("btStrategy").value,
    timeframe: tf,
    limit: lim,
    capital: $("btCapital").value,
    fee_bps: $("btFeeBps").value,
    slippage_bps: $("btSlipBps").value,
    stop_loss_pct: $("btStopLoss").value,
    max_slippage_bps: $("btMaxSlipCap").value,
  });
  try {
    const res = await apiJson(`/api/backtest?${qs.toString()}`);
    showNotice("");
    state.lastBacktest = res.backtest;
    const s = res.backtest.summary;

    const netEl = $("btNetRet");
    netEl.textContent = fmtPct(s.net_return_pct);
    netEl.className = `kpi-val ${s.net_return_pct >= 0 ? "pos" : "neg"}`;
    $("btDragSub").textContent = `Ideal ${fmtPct(s.ideal_return_pct)} · Drag -${fmtUsd(s.execution_drag_usd)}`;

    const hodlEl = $("btHodlRet");
    hodlEl.textContent = fmtPct(s.hodl_return_pct);
    hodlEl.className = `kpi-val ${s.hodl_return_pct >= 0 ? "pos" : "neg"}`;
    $("btAlphaSub").textContent = `Alpha ${fmtPct(s.alpha_vs_hodl_pct)}`;

    $("btMaxDd").textContent = `-${s.max_drawdown_pct}%`;
    $("btSlSub").textContent = s.stop_loss_triggers > 0 ? `${s.stop_loss_triggers} stop-loss exit(s)` : "No stop-loss hit";

    $("btSharpe").textContent = `${s.sharpe_ratio} / ${s.sortino_ratio}`;
    $("btTradesSub").textContent = `${s.num_trades} fills (${s.closed_round_trips} round-trips)`;

    $("btVarCvar").textContent = `-${s.var_95_pct}% / -${s.cvar_95_pct}%`;
    $("btCvarUsdSub").textContent = `Tail loss ~${fmtUsd(s.cvar_95_usd)} / bar`;
    $("btKelly").textContent = `${s.half_kelly_pct}% cap`;

    const pvEl = $("btPlainVerdict");
    if (pvEl) {
      pvEl.classList.remove("hidden");
      if (s.slippage_guard_breached) {
        pvEl.className = "plain-verdict warn";
        pvEl.innerHTML = `<strong>⚠️ High Slippage Warning:</strong> Trading ${fmtUsd($("btCapital").value)} in a single order costs <strong>${res.backtest.assumptions.slippage_bps} bps</strong> per side. Click <strong>✨ Apply Smart Split</strong> on the right to lower your cost!`;
      } else if (s.alpha_vs_hodl_pct > 0) {
        pvEl.className = "plain-verdict";
        pvEl.innerHTML = `<strong>✅ Plain-English Verdict:</strong> After real DEX fees &amp; slippage, this strategy returned <strong>${fmtPct(s.net_return_pct)}</strong> — beating simple Buy &amp; Hold by <strong>${fmtPct(s.alpha_vs_hodl_pct)}</strong>.`;
      } else {
        pvEl.className = "plain-verdict warn";
        pvEl.innerHTML = `<strong>ℹ️ Plain-English Verdict:</strong> In this window, simple Buy &amp; Hold (<strong>${fmtPct(s.hodl_return_pct)}</strong>) beat active trading (<strong>${fmtPct(s.net_return_pct)}</strong>) after swap costs.`;
      }
    }

    const riskBox = $("btRiskAlert");
    const riskNotes = [];
    if (s.slippage_guard_breached) {
      riskNotes.push(
        `SLIPPAGE GUARDRAIL BREACHED: Current ${res.backtest.assumptions.slippage_bps} bps exceeds your ${res.backtest.assumptions.max_slippage_bps} bps cap — reduce trade size or widen limit.`
      );
    }
    if (s.stop_loss_triggers > 0) {
      riskNotes.push(
        `STOP-LOSS ACTIVE: Triggered ${s.stop_loss_triggers} time(s) at -${res.backtest.assumptions.stop_loss_pct}% to cap downside risk.`
      );
    }
    if (riskNotes.length) {
      riskBox.textContent = riskNotes.join("  •  ");
      riskBox.className = `notice ${s.slippage_guard_breached ? "error" : "success"}`;
      riskBox.classList.remove("hidden");
    } else {
      riskBox.classList.add("hidden");
    }

    renderMultiLineChart(
      $("btChartSvg"),
      760,
      250,
      [
        { color: "#94a3b8", dashed: true, values: res.backtest.equity_curve.map((p) => p.ideal_equity) },
        { color: "#38bdf8", dashed: false, values: res.backtest.equity_curve.map((p) => p.hodl_equity) },
        { color: "#10b981", dashed: false, values: res.backtest.equity_curve.map((p) => p.net_equity) },
      ]
    );

    const tbody = $("btTradesBody");
    tbody.innerHTML = "";
    const trades = res.backtest.trades || [];
    if (!trades.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="muted">No strategy signals triggered in this lookback window. Try RSI or DCA.</td></tr>`;
    } else {
      for (const t of trades.slice().reverse()) {
        const dt = new Date(t.ts * 1000).toISOString().slice(0, 10);
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td class="mono">${dt}</td>
          <td class="${t.side.includes("BUY") ? "pos" : "neg"}"><strong>${t.side}</strong></td>
          <td class="mono">${fmtUsd(t.market_price)}</td>
          <td class="mono">${fmtUsd(t.fill_price)}</td>
          <td class="mono">${fmtUsd(t.fee_usd)}</td>
          <td class="mono">${fmtUsd(t.slippage_usd)}</td>
          <td class="mono">${fmtUsd(t.equity_after_usd)}</td>
        `;
        tbody.appendChild(tr);
      }
    }
  } catch (err) {
    showNotice(`Backtest error: ${err.message}`, "error");
  }
}

async function runLpSimulation() {
  if (!state.selectedPool) return;
  const [tf, lim] = $("lpLookback").value.split(":");
  const qs = new URLSearchParams({
    pool: state.selectedPool.address,
    timeframe: tf,
    limit: lim,
    capital: $("lpCapital").value,
    range_pct: $("lpRange").value,
    fee_tier_pct: $("lpFeeTier").value,
    tvl_usd: String(state.selectedPool.tvl_usd || 1000000),
  });
  try {
    const res = await apiJson(`/api/lp-plan?${qs.toString()}`);
    showNotice("");
    state.lastLp = res.lp;
    const s = res.lp.summary;

    $("lpNetVal").textContent = `${fmtUsd(s.net_lp_value_usd)} (${fmtPct(s.net_lp_return_pct)})`;
    $("lpNetVal").className = `kpi-val ${s.net_lp_return_pct >= 0 ? "pos" : "neg"}`;
    $("lpFees").textContent = `+${fmtUsd(s.cumulative_fees_usd)}`;
    $("lpIl").textContent = `${fmtUsd(s.impermanent_loss_usd)} (${s.impermanent_loss_pct}%)`;
    $("lpInRange").textContent = `${s.time_in_range_pct}% · 7d ${s.forward_7d_survival_pct ?? "—"}%`;
    $("lpVsHodl").textContent = `${s.lp_vs_hodl_5050_usd >= 0 ? "+" : ""}${fmtUsd(s.lp_vs_hodl_5050_usd)}`;
    $("lpVsHodl").className = `kpi-val ${s.lp_vs_hodl_5050_usd >= 0 ? "pos" : "neg"}`;
    $("lpBreakEvenVol").textContent = s.break_even_candle_volume_usd > 0 ? fmtUsd(s.break_even_candle_volume_usd) : "$0";
    $("lpStatus").textContent = s.fees_offset_il ? "Fees Offset IL" : "IL Exceeded Fees";
    $("lpStatus").className = `kpi-val ${s.fees_offset_il ? "pos" : "warn-ink"}`;

    const lpPv = $("lpPlainVerdict");
    if (lpPv) {
      lpPv.classList.remove("hidden");
      lpPv.className = s.fees_offset_il ? "plain-verdict" : "plain-verdict warn";
      const surv = s.forward_7d_survival_pct ?? "—";
      lpPv.innerHTML = s.fees_offset_il
        ? `<strong>✅ Good LP Range:</strong> Fees (<strong>+${fmtUsd(s.cumulative_fees_usd)}</strong>) beat impermanent loss, with an estimated <strong>${surv}%</strong> chance of staying in-range over the next 7 days.`
        : `<strong>💡 Range Tip:</strong> Price swings cost more than fees here (7-day stay-in-range odds: <strong>${surv}%</strong>). Click <strong>✨ Auto-Apply Optimal Range</strong> above for a better balance.`;
    }

    $("lpBoundsText").textContent = res.lp.assumptions.is_full_range
      ? `Full Range (0 → ∞) · Entry ${fmtUsd(s.entry_price_usd)}`
      : `Range [${fmtUsd(s.range_low_usd)}, ${fmtUsd(s.range_high_usd)}] · Entry ${fmtUsd(s.entry_price_usd)}`;

    renderMultiLineChart(
      $("lpChartSvg"),
      960,
      250,
      [
        { color: "#38bdf8", dashed: true, values: res.lp.series.map((p) => p.hodl_5050_value) },
        { color: "#10b981", dashed: false, values: res.lp.series.map((p) => p.lp_net_value) },
      ]
    );

    const opt = res.optimizer;
    state.lastLpOptimizer = opt || null;
    if (opt) {
      $("lpOptimalBadge").textContent = `Optimal: ${opt.optimal_label} (${fmtPct(opt.optimal_net_return_pct)})`;
      const fBody = $("lpFrontierBody");
      fBody.innerHTML = "";
      const activeRange = Number($("lpRange").value);
      for (const row of opt.frontier || []) {
        const isBest = row.range_pct === opt.optimal_range_pct;
        const isSel = row.range_pct === activeRange;
        const tr = document.createElement("tr");
        tr.className = `clickable ${isSel ? "selected-row" : ""}`;
        tr.innerHTML = `
          <td><strong>${escapeHtml(row.label)}</strong> ${isBest ? '<span class="tag" style="margin-left:6px;">Optimal</span>' : ""}</td>
          <td>${row.time_in_range_pct}%</td>
          <td class="mono">${row.forward_7d_survival_pct ?? "—"}%</td>
          <td class="pos">+${fmtUsd(row.cumulative_fees_usd)}</td>
          <td class="neg">${fmtUsd(row.impermanent_loss_usd)}</td>
          <td class="${row.net_lp_return_pct >= 0 ? "pos" : "neg"}"><strong>${fmtPct(row.net_lp_return_pct)}</strong></td>
          <td class="${row.lp_vs_hodl_5050_usd >= 0 ? "pos" : "neg"}">${row.lp_vs_hodl_5050_usd >= 0 ? "+" : ""}${fmtUsd(row.lp_vs_hodl_5050_usd)}</td>
        `;
        tr.addEventListener("click", () => {
          $("lpRange").value = String(row.range_pct);
          runLpSimulation();
        });
        fBody.appendChild(tr);
      }
    }
  } catch (err) {
    showNotice(`LP simulation error: ${err.message}`, "error");
  }
}

function renderMultiLineChart(svg, W, H, seriesList) {
  const allVals = seriesList.flatMap((s) => s.values).filter((v) => Number.isFinite(v));
  if (allVals.length < 2) {
    svg.innerHTML = "";
    return;
  }
  const minV = Math.min(...allVals);
  const maxV = Math.max(...allVals);
  const span = maxV - minV || 1;
  const padL = 62;
  const padR = 14;
  const padT = 16;
  const padB = 22;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  let html = "";
  for (let g = 0; g <= 3; g++) {
    const y = padT + (plotH * g) / 3;
    const val = maxV - (span * g) / 3;
    html += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="#1e293b" stroke-width="1"/>`;
    html += `<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#94a3b8" font-size="11">${fmtUsd(val)}</text>`;
  }

  for (const s of seriesList) {
    const pts = s.values
      .map((v, idx) => {
        const x = padL + (idx / Math.max(1, s.values.length - 1)) * plotW;
        const y = padT + plotH - ((v - minV) / span) * plotH;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    const dash = s.dashed ? 'stroke-dasharray="5 5"' : "";
    html += `<polyline fill="none" stroke="${s.color}" stroke-width="2.4" ${dash} points="${pts}"/>`;
  }
  svg.innerHTML = html;
}

async function savePaperPosition(kind) {
  if (!state.tokenData || !state.selectedPool) return;
  const isTrade = kind === "trade";
  const summary = isTrade ? state.lastBacktest?.summary : state.lastLp?.summary;
  if (!summary) {
    showNotice("Run a simulation first before logging.", "error");
    return;
  }
  try {
    await apiJson("/api/paper-positions", {
      method: "POST",
      body: JSON.stringify({
        kind,
        symbol: state.tokenData.symbol,
        mint: state.tokenData.mint,
        pool_address: state.selectedPool.address,
        pool_name: state.selectedPool.name,
        capital_usd: Number(isTrade ? $("btCapital").value : $("lpCapital").value),
        entry_price_usd: state.tokenData.price_usd || 1.0,
        summary,
        wallet_address: state.walletAddress || "",
      }),
    });
    await loadPaperPositions();
    showNotice(`Saved ${kind.toUpperCase()} paper plan to Decision Log.`, "success");
  } catch (err) {
    showNotice(err.message, "error");
  }
}

async function loadPaperPositions() {
  try {
    const res = await apiJson("/api/paper-positions");
    const list = res.positions || [];
    $("paperCount").textContent = String(list.length);
    const tbody = $("paperBody");
    tbody.innerHTML = "";
    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="muted">No logged paper strategies or LP plans yet.</td></tr>`;
      return;
    }
    for (const p of list) {
      const tr = document.createElement("tr");
      const metrics =
        p.kind === "trade"
          ? `Net ${fmtPct(p.summary?.net_return_pct)} · Drag ${fmtUsd(p.summary?.execution_drag_usd)} · MaxDD -${p.summary?.max_drawdown_pct}%`
          : `Net ${fmtPct(p.summary?.net_lp_return_pct)} · Fees ${fmtUsd(p.summary?.cumulative_fees_usd)} · IL ${fmtUsd(p.summary?.impermanent_loss_usd)}`;
      tr.innerHTML = `
        <td><span class="tag ${p.kind === "lp" ? "warn" : ""}">${p.kind.toUpperCase()}</span></td>
        <td><strong>${escapeHtml(p.symbol)}</strong> <span class="muted">${escapeHtml(p.pool_name)}</span></td>
        <td>${fmtUsd(p.capital_usd)}</td>
        <td class="mono">${fmtUsd(p.entry_price_usd)}</td>
        <td class="muted">${escapeHtml(metrics)}</td>
        <td class="mono muted">${p.created_at.slice(0, 16).replace("T", " ")}</td>
        <td><button class="btn-ghost" data-del="${p.id}" style="padding:4px 8px;font-size:0.75rem;">Remove</button></td>
      `;
      tr.querySelector("[data-del]").addEventListener("click", async () => {
        await apiJson(`/api/paper-positions/${p.id}`, { method: "DELETE" });
        loadPaperPositions();
      });
      tbody.appendChild(tr);
    }
  } catch (err) {
    showNotice(err.message, "error");
  }
}

function exportTradesCsv() {
  const trades = state.lastBacktest?.trades || [];
  if (!trades.length) return;
  const header = "timestamp,side,market_price,fill_price,fee_usd,slippage_usd,equity_after_usd\n";
  const rows = trades
    .map((t) => `${new Date(t.ts * 1000).toISOString()},${t.side},${t.market_price},${t.fill_price},${t.fee_usd},${t.slippage_usd},${t.equity_after_usd}`)
    .join("\n");
  const blob = new Blob([header + rows], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `tailedge_${state.tokenData?.symbol || "trades"}.csv`;
  a.click();
}

function escapeHtml(s) {
  return String(s).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
}

async function init() {
  const health = await apiJson("/api/health");
  state.presets = health.preset_tokens || [];
  renderTokenPills();
  await loadPaperPositions();

  $("tabBacktest").addEventListener("click", () => switchTab("backtest"));
  $("tabLp").addEventListener("click", () => switchTab("lp"));
  $("tabPaper").addEventListener("click", () => switchTab("paper"));

  $("loadMintBtn").addEventListener("click", () => {
    const val = $("customMintInput").value.trim();
    if (val) loadToken(val);
  });
  $("poolSelect").addEventListener("change", () => {
    const p = (state.tokenData?.pools || []).find((x) => x.address === $("poolSelect").value);
    if (p) {
      selectPool(p);
      runBacktest();
    }
  });
  $("runBacktestBtn").addEventListener("click", runBacktest);
  $("refreshLadderBtn").addEventListener("click", loadSlippageLadder);
  $("runLpBtn").addEventListener("click", runLpSimulation);
  $("applyOptimalLpBtn").addEventListener("click", () => {
    if (state.lastLpOptimizer) {
      $("lpRange").value = String(state.lastLpOptimizer.optimal_range_pct);
      runLpSimulation();
      showNotice(`Applied mathematically optimal CLMM range: ${state.lastLpOptimizer.optimal_label}`, "success");
    }
  });

  // 1-Click Quant Scenario Presets
  $("scBonkSlip").addEventListener("click", async () => {
    switchTab("backtest");
    $("btStrategy").value = "ema_cross";
    $("btCapital").value = "10000";
    $("btStopLoss").value = "15";
    $("btMaxSlipCap").value = "40";
    await loadToken("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263");
    const lad = await apiJson("/api/slippage-ladder?mint=DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263&sizes=10000");
    const bps = lad.ladder?.[0]?.one_way_slippage_bps;
    if (bps !== null && bps !== undefined) {
      $("btSlipBps").value = String(bps);
      await runBacktest();
    }
  });
  $("scBomeStop").addEventListener("click", async () => {
    switchTab("backtest");
    $("btStrategy").value = "ema_cross";
    $("btCapital").value = "2500";
    $("btStopLoss").value = "15";
    await loadToken("ukHH6c7mMyiWCf1b9pnWe25TSpkDDt3H5pQZgZ74J82");
  });
  $("scOptimalLp").addEventListener("click", async () => {
    switchTab("lp");
    await loadToken("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263");
    await runLpSimulation();
    if (state.lastLpOptimizer) {
      $("lpRange").value = String(state.lastLpOptimizer.optimal_range_pct);
      await runLpSimulation();
    }
  });
  $("savePaperTradeBtn").addEventListener("click", () => savePaperPosition("trade"));
  $("savePaperLpBtn").addEventListener("click", () => savePaperPosition("lp"));
  $("exportCsvBtn").addEventListener("click", exportTradesCsv);

  $("connectWalletBtn").addEventListener("click", async () => {
    const provider = window.phantom?.solana || window.solana;
    if (!provider) {
      showNotice("Phantom wallet not detected. Paper trading works without a wallet too!", "error");
      return;
    }
    try {
      const resp = await provider.connect();
      state.walletAddress = resp.publicKey.toString();
      $("connectWalletBtn").textContent = `${state.walletAddress.slice(0, 4)}...${state.walletAddress.slice(-4)}`;
      showNotice(`Connected Phantom: ${state.walletAddress}`, "success");
    } catch (err) {
      showNotice(`Wallet connect cancelled: ${err.message}`, "error");
    }
  });

  if (state.presets.length) {
    await loadToken(state.presets[0].mint);
  }
}

init();
