// Rating history chart for the dashboard.
// Reads series from <script id="rating-data"> (or, when it has data-src, loads them from
// that URL as {series, problems}) in the shape:
//   [{ platform: "lichess", time_control: "blitz", points: [["2026-01-03", 1650], ...] }, ...]
// Renders a dependency-free SVG line chart with direct labels, legend and hover tooltip.
(function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const TIME_CONTROLS = ["bullet", "blitz", "rapid", "classical"]; // fixed color order
  const LABELS = { bullet: "Bullet", blitz: "Blitz", rapid: "Rapid", classical: "Classical" };
  const PLATFORM_NAMES = { lichess: "Lichess", chesscom: "Chess.com", fide: "ELO" };
  // FIDE calls its classical rating "Standard" and has no bullet rating
  const PLATFORM_LABELS = { fide: { classical: "Standard" } };
  const UNSUPPORTED = {
    fide: { bullet: "Not rated by FIDE" },
    chesscom: { classical: "Not on Chess.com" },
  };
  const HEIGHT = 300;
  const M = { top: 12, right: 84, bottom: 28, left: 44 };
  const DAY = 86400000;

  const dataEl = document.getElementById("rating-data");
  const chartEl = document.getElementById("rating-chart");
  const emptyEl = document.getElementById("rating-empty");
  const legendEl = document.getElementById("rating-legend");
  const problemsEl = document.getElementById("rating-problems");
  const sourcesEl = document.getElementById("rating-sources");
  if (!dataEl || !chartEl) return;

  // Platform keys are compared lowercase, so data-platform="FIDE" and "fide" both work
  const norm = (v) => String(v || "").toLowerCase();

  const prepare = (list) => (list || []).map((s) => ({
    ...s,
    platform: norm(s.platform),
    points: s.points.map(([d, r]) => ({ t: new Date(d + "T00:00:00").getTime(), r })),
  }));
  let allSeries = prepare(JSON.parse(dataEl.textContent || "[]"));

  const state = {
    platform: firstPlatformWithData() || "lichess",
    range: "365",
  };

  function firstPlatformWithData() {
    const s = allSeries.find((x) => x.points.length);
    return s && s.platform;
  }

  function label(tc) {
    return (PLATFORM_LABELS[state.platform] || {})[tc] || LABELS[tc];
  }

  function color(tc) {
    return getComputedStyle(chartEl).getPropertyValue("--series-" + tc).trim();
  }

  function el(name, attrs, parent) {
    const n = document.createElementNS(SVG_NS, name);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }

  function visibleSeries() {
    const series = allSeries
      .filter((s) => s.platform === state.platform && s.points.length)
      .sort((a, b) => TIME_CONTROLS.indexOf(a.time_control) - TIME_CONTROLS.indexOf(b.time_control));
    if (state.range === "all") return series;
    const latest = Math.max(...series.map((s) => s.points[s.points.length - 1].t));
    const cutoff = latest - Number(state.range) * DAY;
    return series
      .map((s) => ({ ...s, points: s.points.filter((p) => p.t >= cutoff) }))
      .filter((s) => s.points.length);
  }

  // ---------- Stat tiles ----------
  function renderTiles(series) {
    document.querySelectorAll("#rating-tiles .tile").forEach((tile) => {
      const s = series.find((x) => x.time_control === tile.dataset.tc);
      const valueEl = tile.querySelector(".tile-value");
      const deltaEl = tile.querySelector(".tile-delta");
      const labelEl = tile.querySelector(".tile-label");
      if (labelEl && labelEl.lastChild) labelEl.lastChild.textContent = label(tile.dataset.tc);
      deltaEl.className = "tile-delta";
      if (!s) {
        tile.classList.add("is-empty");
        valueEl.textContent = "—";
        const note = (UNSUPPORTED[state.platform] || {})[tile.dataset.tc];
        if (note) deltaEl.textContent = note;
        else deltaEl.innerHTML = "&nbsp;";
        return;
      }
      tile.classList.remove("is-empty");
      const first = s.points[0].r;
      const last = s.points[s.points.length - 1].r;
      const diff = last - first;
      valueEl.textContent = last;
      if (diff > 0) { deltaEl.textContent = "▲ +" + diff + " in period"; deltaEl.classList.add("up"); }
      else if (diff < 0) { deltaEl.textContent = "▼ " + diff + " in period"; deltaEl.classList.add("down"); }
      else deltaEl.textContent = "± 0 in period";
    });
  }

  // ---------- Helpers ----------
  function niceTicks(min, max, count) {
    const span = max - min || 1;
    const raw = span / count;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
    const start = Math.floor(min / step) * step;
    const end = Math.ceil(max / step) * step;
    const ticks = [];
    for (let v = start; v <= end + 1e-9; v += step) ticks.push(Math.round(v));
    return ticks;
  }

  function monthTicks(t0, t1) {
    const spanDays = (t1 - t0) / DAY;
    const every = spanDays > 400 ? 3 : spanDays > 120 ? 2 : 1;
    const d = new Date(t0);
    d.setDate(1);
    d.setMonth(d.getMonth() + 1);
    const ticks = [];
    while (d.getTime() <= t1) {
      if (d.getMonth() % every === 0) ticks.push(d.getTime());
      d.setMonth(d.getMonth() + 1);
    }
    return ticks;
  }

  const fmtMonth = (t) => {
    const d = new Date(t);
    return d.getMonth() === 0
      ? d.toLocaleDateString(undefined, { month: "short", year: "numeric" })
      : d.toLocaleDateString(undefined, { month: "short" });
  };
  const fmtDate = (t) =>
    new Date(t).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

  function pointAtOrBefore(points, t) {
    let found = null;
    for (const p of points) {
      if (p.t <= t) found = p;
      else break;
    }
    return found;
  }


  // ---------- Chart ----------
  function renderChart(series) {
    chartEl.querySelectorAll("svg, .chart-tooltip").forEach((n) => n.remove());

    if (!series.length) {
      setEmptyTexts();
      emptyEl.hidden = false;
      legendEl.hidden = true;
      return;
    }
    emptyEl.hidden = true;

    const width = chartEl.clientWidth;
    const iw = width - M.left - M.right;
    const ih = HEIGHT - M.top - M.bottom;

    const allPts = series.flatMap((s) => s.points);
    const t0 = Math.min(...allPts.map((p) => p.t));
    const t1 = Math.max(...allPts.map((p) => p.t));
    const yTicks = niceTicks(Math.min(...allPts.map((p) => p.r)), Math.max(...allPts.map((p) => p.r)), 4);
    const y0 = yTicks[0];
    const y1 = yTicks[yTicks.length - 1];

    const x = (t) => M.left + ((t - t0) / (t1 - t0 || 1)) * iw;
    const y = (r) => M.top + ih - ((r - y0) / (y1 - y0 || 1)) * ih;

    const svg = el("svg", {
      viewBox: `0 0 ${width} ${HEIGHT}`,
      role: "img",
      "aria-label": `Rating history on ${PLATFORM_NAMES[state.platform] || state.platform}`,
    });

    // Gridlines + y labels
    yTicks.forEach((v, i) => {
      el("line", { class: i === 0 ? "baseline" : "gridline", x1: M.left, x2: M.left + iw, y1: y(v), y2: y(v) }, svg);
      const tick = el("text", { class: "tick", x: M.left - 8, y: y(v) + 4, "text-anchor": "end" }, svg);
      tick.textContent = v;
    });

    // X labels
    monthTicks(t0, t1).forEach((t) => {
      const tick = el("text", { class: "tick", x: x(t), y: HEIGHT - 6, "text-anchor": "middle" }, svg);
      tick.textContent = fmtMonth(t);
    });

    // Lines
    series.forEach((s) => {
      const d = s.points.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p.r).toFixed(1)).join(" ");
      el("path", { class: "series-line", d, stroke: color(s.time_control) }, svg);
    });

    // End markers + direct labels (collision-avoided)
    const ends = series.map((s) => {
      const p = s.points[s.points.length - 1];
      return { s, p, ly: y(p.r) };
    });
    ends.sort((a, b) => a.ly - b.ly);
    for (let i = 1; i < ends.length; i++) {
      if (ends[i].ly - ends[i - 1].ly < 15) ends[i].ly = ends[i - 1].ly + 15;
    }
    ends.forEach(({ s, p, ly }) => {
      el("circle", { class: "end-marker", cx: x(p.t), cy: y(p.r), r: 4.5, fill: color(s.time_control) }, svg);
      // Labels sit in a fixed column right of the plot so they never cross other series
      const endLabel = el("text", { class: "end-label", x: M.left + iw + 12, y: ly + 4 }, svg);
      endLabel.textContent = `${label(s.time_control)} ${p.r}`;
    });

    // Hover layer
    const hover = el("g", { visibility: "hidden" }, svg);
    const cross = el("line", { class: "crosshair", y1: M.top, y2: M.top + ih }, hover);
    const markers = series.map((s) => el("circle", { class: "hover-marker", r: 5, fill: color(s.time_control) }, hover));
    const overlay = el("rect", { x: M.left, y: M.top, width: iw, height: ih, fill: "transparent" }, svg);

    chartEl.appendChild(svg);

    const tooltip = document.createElement("div");
    tooltip.className = "chart-tooltip";
    tooltip.hidden = true;
    chartEl.appendChild(tooltip);

    function onMove(evt) {
      const rect = svg.getBoundingClientRect();
      const px = ((evt.clientX - rect.left) / rect.width) * width;
      const t = t0 + ((px - M.left) / iw) * (t1 - t0);

      // Snap to the nearest actual data point across all series
      let snap = allPts[0].t;
      for (const p of allPts) if (Math.abs(p.t - t) < Math.abs(snap - t)) snap = p.t;
      const sx = x(snap);

      cross.setAttribute("x1", sx);
      cross.setAttribute("x2", sx);
      let rows = "";
      series.forEach((s, i) => {
        const p = pointAtOrBefore(s.points, snap);
        if (!p) { markers[i].setAttribute("visibility", "hidden"); return; }
        markers[i].setAttribute("visibility", "visible");
        markers[i].setAttribute("cx", x(p.t));
        markers[i].setAttribute("cy", y(p.r));
        rows += `<div class="tt-row"><span class="swatch" style="background:${color(s.time_control)}"></span>` +
          `<span class="tt-name">${label(s.time_control)}</span><span class="tt-value">${p.r}</span></div>`;
      });
      hover.setAttribute("visibility", "visible");

      tooltip.innerHTML = `<div class="tt-date">${fmtDate(snap)}</div>${rows}`;
      tooltip.hidden = false;
      const scale = rect.width / width;
      const tw = tooltip.offsetWidth;
      let left = sx * scale + 14;
      if (left + tw > rect.width) left = sx * scale - tw - 14;
      tooltip.style.left = left + "px";
      tooltip.style.top = M.top + "px";
    }

    function onLeave() {
      hover.setAttribute("visibility", "hidden");
      tooltip.hidden = true;
    }

    overlay.addEventListener("pointermove", onMove);
    overlay.addEventListener("pointerdown", onMove);
    overlay.addEventListener("pointerleave", onLeave);

    // Legend (only needed for 2+ series)
    legendEl.innerHTML = "";
    legendEl.hidden = series.length < 2;
    series.forEach((s) => {
      const li = document.createElement("li");
      li.innerHTML = `<span class="swatch" style="background:${color(s.time_control)}"></span>${label(s.time_control)}`;
      legendEl.appendChild(li);
    });
  }

  function render() {
    const series = visibleSeries();
    renderTiles(series);
    renderChart(series);
  }

  // ---------- Filters ----------
  function bindSegmented(groupId, key, attr) {
    const group = document.getElementById(groupId);
    if (!group) return;
    group.querySelectorAll("button").forEach((btn) => {
      btn.setAttribute("aria-pressed", String(norm(btn.dataset[attr]) === state[key]));
      btn.addEventListener("click", () => {
        state[key] = norm(btn.dataset[attr]);
        group.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        render();
      });
    });
  }

  function syncButtons(groupId, key, attr) {
    document.querySelectorAll(`#${groupId} button`).forEach((b) =>
      b.setAttribute("aria-pressed", String(norm(b.dataset[attr]) === state[key])));
  }

  // ---------- Loading the user's real ratings ----------
  // The empty chart says what actually happened (only when accounts are linked)
  const emptyTitle = document.getElementById("rating-empty-title");
  const emptyText = document.getElementById("rating-empty-text");
  const emptyLink = document.getElementById("rating-empty-link");
  const linkedPlatforms = emptyText ? (emptyText.dataset.linked || "").split(",").filter(Boolean) : [];
  let loading = false;

  function setEmptyTexts() {
    if (!emptyTitle || loading) return;
    const name = PLATFORM_NAMES[state.platform] || state.platform;
    const hasAny = allSeries.some((s) => s.platform === state.platform && s.points.length);
    emptyLink.hidden = true;
    if (hasAny) {
      emptyTitle.textContent = "Nothing in this period";
      emptyText.textContent = `No ${name} ratings in the chosen period. Choose a longer one, such as All, above the chart.`;
    } else if (!linkedPlatforms.includes(state.platform)) {
      emptyTitle.textContent = state.platform === "fide" ? "No FIDE/SSF ID added" : `No ${name} account linked`;
      emptyText.textContent = state.platform === "fide"
        ? "Add your FIDE ID or SSF member ID on My account to see your ELO ratings here."
        : `Link your ${name} account on My account to see its ratings here.`;
      emptyLink.hidden = false;
    } else {
      emptyTitle.textContent = `No ${name} ratings found`;
      emptyText.textContent = `${name} didn't send any rated games for this account.`;
    }
  }

  function showProblems(problems) {
    if (!problemsEl) return;
    problemsEl.innerHTML = "";
    (problems || []).forEach((text) => {
      const li = document.createElement("li");
      li.textContent = text;
      problemsEl.appendChild(li);
    });
    problemsEl.hidden = !problemsEl.children.length;
  }

  async function load(url) {
    loading = true;
    emptyEl.classList.add("is-loading");
    let userPicked = false;
    document.querySelectorAll("#platform-filter button").forEach((b) =>
      b.addEventListener("click", () => { userPicked = true; }, { once: true }));
    try {
      const resp = await fetch(url, { headers: { Accept: "application/json" } });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const data = await resp.json();
      allSeries = prepare(data.series);
      showProblems(data.problems);
      if (sourcesEl && (data.sources || []).length) {
        sourcesEl.textContent = "Source: " + data.sources.join(" · ");
        sourcesEl.hidden = false;
      }
      if (!userPicked) {
        state.platform = firstPlatformWithData() || state.platform;
        syncButtons("platform-filter", "platform", "platform");
      }
    } catch (err) {
      showProblems(["The ratings couldn't be loaded. Reload the page to try again."]);
    }
    loading = false;
    emptyEl.classList.remove("is-loading");
    render();
  }

  bindSegmented("platform-filter", "platform", "platform");
  bindSegmented("range-filter", "range", "range");

  let resizeTimer;
  new ResizeObserver(() => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(render, 60);
  }).observe(chartEl);

  document.addEventListener("themechange", render);
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", render);

  if (dataEl.dataset.src) {
    loading = true; // keep "Loading ratings…" until the answer is in
    emptyEl.classList.add("is-loading");
  }
  render();
  if (dataEl.dataset.src) load(dataEl.dataset.src);
})();
