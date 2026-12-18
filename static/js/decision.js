(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const inr = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
  const money = (n) => (n < 0 ? "-₹" : "₹") + inr.format(Math.abs(Math.round(n)));
  const rupee = (s) => String(s).replace(/Rs\s?/g, "₹");
  const esc = (s) =>
    String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const form = $("#decisionForm");
  const resultsEl = $("#results");
  let reference = null;
  let lastResult = null;

  // ---------------------------------------------------------------- API
  async function api(url, options = {}) {
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) {
      window.location.href = "/login";
      throw new Error("Please log in.");
    }
    if (!response.ok) throw new Error(data.error || "Something went wrong.");
    return data;
  }

  // ---------------------------------------------------------------- setup
  async function init() {
    try {
      reference = await api("/api/decision/reference");
    } catch (e) {
      reference = null;
    }
    const crops = reference
      ? Object.entries(reference.crops).map(([k, v]) => [k, v.label])
      : [["wheat", "Wheat"], ["rice", "Rice (paddy)"], ["maize", "Maize"], ["pulses", "Pulses"], ["cotton", "Cotton"], ["sugarcane", "Sugarcane"], ["potato", "Potato"], ["onion", "Onion"], ["tomato", "Tomato"]];
    $("#cropSelect").innerHTML = crops.map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join("");
    updateMoistHint();
    addLotRow();
    addLotRow();
  }

  function updateMoistHint() {
    const crop = $("#cropSelect").value;
    const safe = reference && reference.crops[crop] ? reference.crops[crop].safeMoisture : null;
    $("#moistHint").textContent = safe ? `(safe: up to ${safe}%)` : "(not used for this crop)";
  }
  $("#cropSelect").addEventListener("change", updateMoistHint);
  $("#procCheck").addEventListener("change", (e) => form.classList.toggle("proc-on", e.target.checked));

  // ---------------------------------------------------------------- tabs
  $$(".tab").forEach((btn) =>
    btn.addEventListener("click", () => {
      $$(".tab").forEach((b) => b.classList.toggle("active", b === btn));
      $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + btn.dataset.tab));
      if (btn.dataset.tab === "history") loadHistory();
    })
  );

  // ---------------------------------------------------------------- form <-> payload
  function readForm() {
    const payload = {};
    $$("input, select", form).forEach((el) => {
      if (!el.name) return;
      if (el.type === "checkbox") {
        payload[el.name] = el.checked;
        return;
      }
      const v = el.value.trim();
      if (v !== "") payload[el.name] = el.type === "number" ? Number(v) : v;
    });
    return payload;
  }

  function fillForm(values) {
    form.reset();
    form.classList.remove("proc-on");
    Object.entries(values).forEach(([k, v]) => {
      const el = form.elements[k];
      if (!el) return;
      if (el.type === "checkbox") el.checked = !!v;
      else el.value = v;
    });
    if (values.processingAvailable) form.classList.add("proc-on");
    updateMoistHint();
  }

  const EXAMPLES = {
    tomato: { persona: "farmer", crop: "tomato", quantityQtl: 60, grade: "B", damagePct: 6, daysSinceHarvest: 1, storageType: "none", currentPrice: 1200, destinationPrice: 1900, distanceKm: 90, transportMode: "truck", rainProbabilityPct: 50, cashNeededWithinDays: 5, processingAvailable: true, processingUnitKm: 15 },
    wheat: { persona: "farmer", crop: "wheat", quantityQtl: 120, grade: "B", moisturePct: 13.5, damagePct: 2, daysSinceHarvest: 3, storageType: "farm_shed", storageCapacityQtl: 120, currentPrice: 2300, priceForecast14: 2350, priceForecast30: 2450, msp: 2275, rainProbabilityPct: 30, cashNeededWithinDays: 45, distanceKm: 60, destinationPrice: 2420 },
    onion: { persona: "aggregator", crop: "onion", quantityQtl: 400, grade: "A", damagePct: 4, daysSinceHarvest: 3, storageType: "cold_storage", storageCostPerQtlMonth: 35, currentPrice: 1500, priceForecast14: 1700, priceForecast30: 2100, rainProbabilityPct: 20, interestRatePct: 14, costBasisPerQtl: 1100, distanceKm: 250, destinationPrice: 1900, transportMode: "truck", processingAvailable: true, processingUnitKm: 40 },
    warehouse: { persona: "operator", crop: "wheat", quantityQtl: 500, grade: "A", moisturePct: 11, damagePct: 1, daysSinceHarvest: 10, storageType: "warehouse", storageCapacityQtl: 300, storageTempC: 27, storageHumidityPct: 60, currentPrice: 2300, priceForecast14: 2350, priceForecast30: 2450, distanceKm: 200, destinationPrice: 2500, transportMode: "truck" },
  };
  $("#exampleSelect").addEventListener("change", (e) => {
    if (e.target.value) fillForm(EXAMPLES[e.target.value]);
    e.target.value = "";
  });

  $("#useYield").addEventListener("click", async () => {
    const status = $("#formStatus");
    status.className = "status";
    status.textContent = "Looking for your latest yield estimate…";
    try {
      const rows = await api("/api/history");
      const latest = Array.isArray(rows) ? rows[0] : null;
      if (!latest) throw new Error("No saved yield estimate yet. Run Estimate Yield first.");
      const crop = String(latest.crop || "").toLowerCase();
      if (reference && reference.crops[crop]) form.elements.crop.value = crop;
      const total = Number(latest.total_yield ?? latest.totalYield);
      if (total > 0) form.elements.quantityQtl.value = Math.round(total * 10) / 10;
      updateMoistHint();
      status.textContent = `Filled quantity and crop from your ${latest.place || "latest"} estimate.`;
    } catch (err) {
      status.className = "status error";
      status.textContent = err.message;
    }
  });

  // ---------------------------------------------------------------- run single lot
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const status = $("#formStatus");
    const btn = $("#runBtn");
    $$("input.bad", form).forEach((i) => i.classList.remove("bad"));
    const missing = ["quantityQtl", "currentPrice"].filter((n) => !form.elements[n].value.trim());
    if (missing.length) {
      missing.forEach((n) => form.elements[n].classList.add("bad"));
      status.className = "status error";
      status.textContent = "Quantity and today's local price are needed.";
      return;
    }
    btn.disabled = true;
    status.className = "status";
    status.textContent = "Comparing options…";
    try {
      lastResult = await api("/api/decision/analyze", { method: "POST", body: JSON.stringify(readForm()) });
      renderResult(lastResult);
      status.textContent = "";
      if (window.matchMedia("(max-width: 1000px)").matches) resultsEl.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
      status.className = "status error";
      status.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });

  // ---------------------------------------------------------------- rendering
  function renderResult(r) {
    const rec = r.recommendation;
    const avail = r.options.filter((o) => o.available);
    const maxNet = Math.max(...avail.map((o) => o.net), 1);
    const minNet = Math.min(...avail.map((o) => o.net));
    const scaleBase = Math.min(0, minNet);

    const html = [];
    html.push(`
      <div class="rec">
        <span class="tag">RECOMMENDED · ${esc(rec.action)}</span>
        <h3>${esc(rupee(rec.label))}</h3>
        <p>${esc(rupee(rec.headline))}</p>
        <div class="kpis">
          <div class="kpi"><span>Expected net value</span><b>${money(rec.netValue)}</b></div>
          <div class="kpi"><span>Versus selling locally now</span><b class="${rec.vsSellNow > 0 ? "pos" : ""}">${rec.vsSellNow >= 0 ? "+" : ""}${money(rec.vsSellNow)}</b></div>
          ${rec.profit !== null ? `<div class="kpi"><span>Profit after cost basis</span><b>${money(rec.profit)}</b></div>` : ""}
          ${rec.holdDays ? `<div class="kpi"><span>Hold for about</span><b>${Math.round(rec.holdDays)} days</b></div>` : ""}
          <div class="kpi"><span>Spread, best vs worst option</span><b>${money(rec.avoidedLoss)}</b></div>
        </div>
        <div class="conf">Confidence: <b class="${esc(rec.confidence.level)}">${esc(rec.confidence.level)}</b>
          · inputs measured: ${r.dataCompleteness.score}%${rec.confidence.reasons.length ? " · " + esc(rec.confidence.reasons.join("; ")) : ""}</div>
      </div>`);

    html.push(`<div class="card"><h4>Signals behind this decision <small>crop · storage · spoilage · logistics · price · weather · cash</small></h4>
      <div class="signals">${r.signals
        .map(
          (s) => `<div class="sig ${esc(s.status)}"><b>${esc(s.label)} <span class="dot">${esc(s.status)}</span></b>
        <span class="val">${esc(rupee(s.value))}</span><p>${esc(rupee(s.message))}</p></div>`
        )
        .join("")}</div></div>`);

    html.push(`<div class="card"><h4>The four options, side by side <small>net rupees after spoilage, storage, transport, fees and cost of capital</small></h4>
      ${r.options
        .map((o, i) => {
          if (!o.available) {
            return `<div class="opt off"><div class="name">${esc(rupee(o.label))}</div><div class="amt">n/a</div><div class="detail">${esc(rupee(o.reason))}</div></div>`;
          }
          const pct = Math.max(2, ((o.net - scaleBase) / (maxNet - scaleBase || 1)) * 100);
          return `<div class="opt"><div class="name">${esc(rupee(o.label))}${o.action === rec.action ? '<span class="best">BEST</span>' : ""}</div>
            <div class="amt">${money(o.net)}</div>
            <div class="bar"><i style="width:${pct.toFixed(1)}%"></i></div>
            <div class="detail">${esc(rupee(o.detail))}</div>
            <div class="meta"><span>Per quintal <b>${money(o.netPerQtl)}</b></span><span>Downside case <b>${money(o.downside)}</b></span>
              <span>Spoilage loss <b>${o.spoilageLossPct}%</b> (${money(o.spoilageLossValue)})</span><span>Risk score <b>${o.riskScore}/100</b></span></div></div>`;
        })
        .join("")}</div>`);

    if (r.holdCurve && r.holdCurve.length > 1) {
      html.push(`<div class="card chart"><h4>How long to hold <small>net value by day of sale</small></h4>${holdChart(r)}</div>`);
    }

    const leak = r.leakage || [];
    if (leak.length) {
      const top = Math.max(...leak.map((l) => l.amount), 1);
      html.push(`<div class="card"><h4>Where the money leaks <small>for the recommended option</small></h4><div class="leak">${leak
        .map((l) => `<div class="leak-row"><span>${esc(l.item)}</span><div class="bar"><i style="width:${((l.amount / top) * 100).toFixed(0)}%"></i></div><span>${money(l.amount)}</span></div>`)
        .join("")}</div></div>`);
    }

    if (r.storageUnlock) {
      const u = r.storageUnlock;
      html.push(`<div class="unlock"><b>Storage would unlock value.</b> Access to a dry warehouse could add about ${money(u.extraValue)} by holding ~${u.holdDays} days.
        Renting is worthwhile up to roughly ${money(u.maxRentPerQtlMonth)} per quintal per month.</div>`);
    }
    if (r.notes && r.notes.length) html.push(`<div class="unlock">${esc(r.notes.join(" "))}</div>`);

    const be = r.breakeven || {};
    const triggers = Object.values(be).map((b) => b.text).filter(Boolean);
    if (triggers.length) html.push(`<div class="card"><h4>What would change the answer</h4><div class="triggers">${triggers.map((t) => `<div>${esc(rupee(t))}</div>`).join("")}</div></div>`);

    html.push(`<div class="card"><h4>Action plan</h4><ol class="plan">${r.actionPlan.map((s) => `<li>${esc(rupee(s))}</li>`).join("")}</ol></div>`);

    const po = r.priceOutlook;
    html.push(`<div class="card assume"><details><summary>Assumptions and data used (${r.assumptions.length} defaults applied)</summary>
      <ul><li>Price outlook from ${esc(po.source)}: ${po.monthlyDriftPct}%/month drift, ${po.monthlyVolatilityPct}%/month volatility; expected ₹${inr.format(po.p14)} in 14 days, ₹${inr.format(po.p30)} in 30 days.</li>
      ${r.liveSources.length ? `<li>Live signals used: ${esc(r.liveSources.join(", "))}.</li>` : ""}
      ${r.assumptions.map((a) => `<li><b>${esc(a.field)}</b> = ${esc(a.value)}: ${esc(a.reason)}</li>`).join("")}
      <li>${esc(r.disclaimer)}</li></ul></details></div>`);

    html.push(`<div class="actions"><button class="ghost" id="copyBtn" type="button">Copy summary</button><button class="ghost" id="printBtn" type="button">Print / save as PDF</button></div>`);

    resultsEl.innerHTML = html.join("");
    $("#copyBtn").addEventListener("click", copySummary);
    $("#printBtn").addEventListener("click", () => window.print());
  }

  function holdChart(r) {
    const pts = r.holdCurve;
    const W = 560, H = 230, L = 58, R = 14, T = 14, B = 34;
    const xs = pts.map((p) => p.day);
    const sellNet = r.options.find((o) => o.action === "SELL").net;
    const ys = pts.flatMap((p) => [p.net, p.downNet]).concat([sellNet]);
    let lo = Math.min(...ys), hi = Math.max(...ys);
    const pad = (hi - lo) * 0.12 || 1;
    lo -= pad; hi += pad;
    const x = (d) => L + ((d - xs[0]) / (xs[xs.length - 1] - xs[0] || 1)) * (W - L - R);
    const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
    const line = (key) => pts.map((p, i) => `${i ? "L" : "M"}${x(p.day).toFixed(1)},${y(p[key]).toFixed(1)}`).join(" ");
    const best = r.recommendation.action === "STORE" ? r.recommendation.holdDays : null;
    let grid = "";
    for (let i = 0; i <= 3; i++) {
      const v = lo + ((hi - lo) * i) / 3;
      grid += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="rgba(255,255,255,.07)"/><text x="${L - 6}" y="${y(v) + 4}" fill="#8ea297" font-size="10" text-anchor="end">${(v / 1000).toFixed(0)}k</text>`;
    }
    const ticks = pts.filter((_, i) => i % 2 === 0 || i === pts.length - 1)
      .map((p) => `<text x="${x(p.day)}" y="${H - 12}" fill="#8ea297" font-size="10" text-anchor="middle">${p.day}d</text>`).join("");
    const bestMark = best ? `<line x1="${x(best)}" x2="${x(best)}" y1="${T}" y2="${H - B}" stroke="#5eeb8a" stroke-dasharray="4 4" opacity=".7"/>` : "";
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Net value by holding period">${grid}
      <line x1="${L}" x2="${W - R}" y1="${y(sellNet)}" y2="${y(sellNet)}" stroke="#87c8ff" stroke-dasharray="6 4"/>
      ${bestMark}<path d="${line("downNet")}" fill="none" stroke="#e7c85e" stroke-width="2"/>
      <path d="${line("net")}" fill="none" stroke="#5eeb8a" stroke-width="2.5"/>${ticks}</svg>
      <div class="legend"><span><i style="background:#5eeb8a"></i>Expected net</span><span><i style="background:#e7c85e"></i>Downside case</span><span><i style="background:#87c8ff"></i>Sell now</span></div>`;
  }

  function copySummary() {
    const r = lastResult;
    if (!r) return;
    const rec = r.recommendation;
    const lines = [
      `DRONACHARYA harvest decision: ${r.quantityQtl} qtl ${r.cropLabel} (${r.personaLabel})`,
      `Recommended: ${rupee(rec.label)}. ${rupee(rec.headline)}`,
      `Expected net: ${money(rec.netValue)} (${rec.vsSellNow >= 0 ? "+" : ""}${money(rec.vsSellNow)} vs selling locally now). Confidence ${rec.confidence.level}.`,
      ...r.options.filter((o) => o.available).map((o) => `- ${rupee(o.label)}: ${money(o.net)}, spoilage ${o.spoilageLossPct}%`),
      "Plan:", ...r.actionPlan.map((s, i) => `${i + 1}. ${rupee(s)}`),
    ];
    navigator.clipboard.writeText(lines.join("\n")).then(
      () => { $("#copyBtn").textContent = "Copied"; setTimeout(() => ($("#copyBtn").textContent = "Copy summary"), 1600); },
      () => { $("#copyBtn").textContent = "Copy failed"; }
    );
  }

  // ---------------------------------------------------------------- portfolio
  const STORAGE_OPTS = [["none", "None"], ["open_yard", "Open yard"], ["farm_shed", "Farm shed"], ["warehouse", "Warehouse"], ["cold_storage", "Cold storage"]];
  const lotsBody = $("#lotsTable tbody");

  function addLotRow(v = {}) {
    const crops = $("#cropSelect").innerHTML;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><input data-k="name" type="text" placeholder="Lot name" value="${esc(v.name || "")}"></td>
      <td><select data-k="crop">${crops}</select></td>
      <td><input data-k="quantityQtl" type="number" min="0.1" step="any" value="${v.quantityQtl ?? ""}"></td>
      <td><input data-k="currentPrice" type="number" min="1" step="any" value="${v.currentPrice ?? ""}"></td>
      <td><select data-k="storageType">${STORAGE_OPTS.map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select></td>
      <td><input data-k="daysSinceHarvest" type="number" min="0" step="any" value="${v.daysSinceHarvest ?? ""}"></td>
      <td><input data-k="moisturePct" type="number" min="0" max="100" step="any" value="${v.moisturePct ?? ""}"></td>
      <td><input data-k="destinationPrice" type="number" min="1" step="any" value="${v.destinationPrice ?? ""}"></td>
      <td><input data-k="distanceKm" type="number" min="0" step="any" value="${v.distanceKm ?? ""}"></td>
      <td><button type="button" class="ghost" aria-label="Remove lot">✕</button></td>`;
    if (v.crop) $("[data-k=crop]", tr).value = v.crop;
    if (v.storageType) $("[data-k=storageType]", tr).value = v.storageType;
    $("button", tr).addEventListener("click", () => tr.remove());
    lotsBody.appendChild(tr);
  }
  $("#pfAdd").addEventListener("click", () => addLotRow());
  $("#pfSample").addEventListener("click", () => {
    lotsBody.innerHTML = "";
    [
      { name: "Tomato, Gate 1", crop: "tomato", quantityQtl: 80, currentPrice: 1100, storageType: "none", daysSinceHarvest: 1, destinationPrice: 1800, distanceKm: 70 },
      { name: "Onion, Cold room A", crop: "onion", quantityQtl: 500, currentPrice: 1450, storageType: "cold_storage", daysSinceHarvest: 5, destinationPrice: 1800, distanceKm: 250 },
      { name: "Wheat, Shed 2", crop: "wheat", quantityQtl: 800, currentPrice: 2300, storageType: "warehouse", daysSinceHarvest: 20, moisturePct: 12, destinationPrice: 2480, distanceKm: 180 },
      { name: "Maize, Yard", crop: "maize", quantityQtl: 300, currentPrice: 2000, storageType: "open_yard", daysSinceHarvest: 8, moisturePct: 16 },
      { name: "Potato, Cold room B", crop: "potato", quantityQtl: 400, currentPrice: 900, storageType: "cold_storage", daysSinceHarvest: 14 },
    ].forEach(addLotRow);
  });

  $("#pfRun").addEventListener("click", async () => {
    const status = $("#pfStatus");
    const lots = $$("tr", lotsBody).map((tr) => {
      const lot = {};
      $$("[data-k]", tr).forEach((el) => {
        const v = el.value.trim();
        if (v !== "") lot[el.dataset.k] = el.type === "number" ? Number(v) : v;
      });
      return lot;
    }).filter((l) => l.quantityQtl || l.currentPrice);
    if (!lots.length) {
      status.className = "status error";
      status.textContent = "Add at least one lot with quantity and price.";
      return;
    }
    status.className = "status";
    status.textContent = "Ranking lots…";
    try {
      const data = await api("/api/decision/portfolio", { method: "POST", body: JSON.stringify({ persona: $("#pfPersona").value, lots }) });
      renderPortfolio(data);
      status.textContent = "";
    } catch (err) {
      status.className = "status error";
      status.textContent = err.message;
    }
  });

  function renderPortfolio(data) {
    const t = data.totals;
    const urg = (u) => (u >= 100 ? "high" : u >= 60 ? "mid" : "low");
    $("#pfResults").innerHTML = `
      <div class="totals">
        <div class="kpi panel"><span>Lots / quintals</span><b>${t.lots} / ${inr.format(t.quantityQtl)}</b></div>
        <div class="kpi panel"><span>Expected net, all lots</span><b>${money(t.expectedNet)}</b></div>
        <div class="kpi panel"><span>Gain vs selling everything now</span><b class="pos">${t.gainVsSellAll >= 0 ? "+" : ""}${money(t.gainVsSellAll)}</b></div>
        <div class="kpi panel"><span>Value exposed to spoilage</span><b>${money(t.valueAtRisk)}</b></div>
      </div>
      <div class="panel"><h2>Action queue <small style="color:var(--muted);font-weight:400;font-size:13px">most urgent first</small></h2>
      <div class="table-scroll"><table class="queue"><thead><tr><th>#</th><th>Lot</th><th>Do this</th><th>Expected net</th><th>Gain vs sell now</th><th>Spoilage</th><th>At risk</th><th>Urgency</th><th>Confidence</th></tr></thead><tbody>
      ${data.queue.map((r, i) => `<tr><td>${i + 1}</td><td><b>${esc(r.lot)}</b><br><small style="color:var(--muted)">${esc(r.crop)} · ${inr.format(r.quantityQtl)} qtl</small></td>
        <td><span class="badge ${esc(r.action)}">${esc(r.action)}</span><br><small>${esc(rupee(r.label))}${r.holdDays ? ` (~${Math.round(r.holdDays)}d)` : ""}</small></td>
        <td>${money(r.netValue)}</td><td>${r.vsSellNow >= 0 ? "+" : ""}${money(r.vsSellNow)}</td><td><small>${esc(r.spoilage)}</small></td>
        <td>${money(r.valueAtRisk)}</td><td class="urg ${urg(r.urgency)}">${r.urgency}${r.redSignals.length ? `<br><small style="font-weight:400;color:var(--red)">${esc(r.redSignals.join(", "))}</small>` : ""}</td>
        <td>${esc(r.confidence)}</td></tr>`).join("")}
      </tbody></table></div>
      ${data.errors.length ? `<div class="err-list">Skipped: ${data.errors.map((e) => `${esc(e.lot)} (${esc(e.error)})`).join("; ")}</div>` : ""}</div>`;
  }

  // ---------------------------------------------------------------- history
  async function loadHistory() {
    const box = $("#historyList");
    box.innerHTML = '<p class="empty">Loading…</p>';
    try {
      const rows = await api("/api/decision/history");
      if (!rows.length) {
        box.innerHTML = '<p class="empty">No saved decisions yet. Run a comparison and it will appear here.</p>';
        return;
      }
      box.innerHTML = rows.map((r) => `<div class="hist-row"><div><b>${esc(r.crop)}</b> · ${inr.format(r.quantity_qtl)} qtl · <span class="badge ${esc(r.recommended_action)}">${esc(r.recommended_action)}</span>
        <small>${esc(r.created_at)} · expected net ${money(r.net_value || 0)}</small></div><button class="ghost" data-id="${r.id}" type="button">Open</button></div>`).join("");
      $$("button[data-id]", box).forEach((b) => b.addEventListener("click", async () => {
        const run = await api("/api/decision/history/" + b.dataset.id);
        if (run.input) fillForm(run.input);
        lastResult = run;
        $$(".tab")[0].click();
        renderResult(run);
      }));
    } catch (err) {
      box.innerHTML = `<p class="empty">${esc(err.message)}</p>`;
    }
  }

  init();
})();
