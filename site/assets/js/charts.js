// Small SVG chart kit: line, columns, heatmap, sparkline, bar list.
// Thin marks, hairline grids, a crosshair/tooltip layer, and a table view for every chart.
import { el, t, fmtDayShort, fmtDay } from "./core.js";

const NS = "http://www.w3.org/2000/svg";
function s(tag, attrs = {}, ...kids) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) n.setAttribute(k, v);
  for (const c of kids.flat()) if (c) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return n;
}

export function niceTicks(max, count = 4) {
  if (!(max > 0)) return [0, 1];
  const raw = max / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((st) => st >= raw) || 10 * mag;
  const ticks = [];
  for (let v = 0; v <= max + step * 0.001; v += step) ticks.push(+v.toFixed(10));
  if (ticks[ticks.length - 1] < max) ticks.push(+(ticks[ticks.length - 1] + step).toFixed(10));
  return ticks;
}

function dateTicks(days, width) {
  const n = days.length;
  const want = Math.max(2, Math.min(n, Math.floor(width / 90)));
  const step = Math.max(1, Math.ceil(n / want));
  const idx = [];
  for (let i = n - 1; i >= 0; i -= step) idx.unshift(i);
  return idx;
}

/** Replace a tooltip's content; absent parts (null) are left out rather than written as "null". */
function fill(tip, ...kids) {
  tip.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
}

function tooltipBox(container) {
  let tip = container.querySelector(":scope > .tooltip");
  if (!tip) { tip = el("div", { class: "tooltip", role: "status" }); tip.hidden = true; container.append(tip); }
  return tip;
}
function placeTip(tip, container, x, y) {
  tip.hidden = false;
  const cw = container.clientWidth, tw = tip.offsetWidth;
  let left = x + 14;
  if (left + tw > cw) left = Math.max(0, x - tw - 14);
  tip.style.left = `${left}px`;
  tip.style.top = `${Math.max(0, y - 10)}px`;
}

/** Wire a plate's "Table" toggle: chart ↔ table view. */
export function withTable(plate, chartNode, tableFn) {
  const tools = plate.querySelector(".plate-tools");
  const holder = el("div", { class: "table-wrap" });
  holder.hidden = true;
  chartNode.after(holder);
  if (!tools) return;
  const btn = el("button", { class: "linkish", type: "button", "aria-pressed": "false" }, t("table.show"));
  btn.addEventListener("click", () => {
    const show = holder.hidden;
    if (show) holder.replaceChildren(tableFn());
    holder.hidden = !show;
    chartNode.hidden = show;
    btn.setAttribute("aria-pressed", String(show));
    btn.textContent = show ? t("table.hide") : t("table.show");
  });
  tools.append(btn);
}

/** A chart's numbers as a table, one row per day. Each column may bring its own format (`fmt`); `rowNote(i)`
 *  marks a row (a day still being collected, say). */
export function tableOf(days, series, fmt, rowNote) {
  return el("table", { class: "table-view" },
    el("thead", {}, el("tr", {}, el("th", { scope: "col" }, t("table.day")), ...series.map((sr) => el("th", { scope: "col" }, sr.label)))),
    el("tbody", {}, days.map((d, i) => {
      const note = rowNote ? rowNote(i) : "";
      return el("tr", { class: note ? "open" : null }, el("th", { scope: "row" }, fmtDay(d), note ? el("small", {}, ` ${note}`) : null),
        ...series.map((sr) => el("td", {}, sr.values[i] === null || sr.values[i] === undefined ? "–" : (sr.fmt || fmt)(sr.values[i]))));
    })));
}

function responsive(container, draw) {
  let last = 0;
  const run = () => {
    const w = Math.round(container.clientWidth);
    if (w && w !== last) { last = w; draw(w); }
  };
  run();
  if (typeof ResizeObserver !== "undefined") {
    let raf;
    new ResizeObserver(() => { cancelAnimationFrame(raf); raf = requestAnimationFrame(run); }).observe(container);
  }
}

/**
 * Line chart over days.
 * series: [{label, color, values, width=2, dots=false, dim=false}]
 */
export function lineChart(container, { days, series, yFormat, height = 240, legend = true, yMax, tipExtra, openFrom }) {
  container.classList.add("chart");
  if (legend && series.filter((x) => !x.hideLegend).length > 1) {
    container.before(el("div", { class: "legend" }, series.filter((x) => !x.hideLegend).map((sr) =>
      el("span", { class: "item" }, el("span", { class: "key", style: { background: sr.color, height: sr.dots && !sr.line ? ".45rem" : "2px", width: sr.dots && !sr.line ? ".45rem" : "1rem", borderRadius: sr.dots && !sr.line ? "50%" : "1px" } }), sr.label))));
  }
  responsive(container, (W) => {
    const H = height, m = { l: 44, r: 12, t: 10, b: 26 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const max = yMax ?? Math.max(1e-9, ...series.flatMap((sr) => sr.values.filter((v) => v !== null && v !== undefined)));
    const ticks = niceTicks(max);
    const top = ticks[ticks.length - 1] || 1;
    const x = (i) => m.l + (days.length === 1 ? iw / 2 : (i / (days.length - 1)) * iw);
    const y = (v) => m.t + ih - (v / top) * ih;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", tabindex: "0",
      "aria-label": series.map((sr) => sr.label).join(", ") });
    const grid = s("g", { class: "grid" });
    for (const tk of ticks) {
      grid.append(s("line", { x1: m.l, x2: W - m.r, y1: y(tk), y2: y(tk) }));
      grid.append(s("text", { x: m.l - 6, y: y(tk) + 4, "text-anchor": "end" }, yFormat(tk)));
    }
    svg.append(grid);
    const axis = s("g", { class: "axis" }, s("line", { x1: m.l, x2: W - m.r, y1: m.t + ih, y2: m.t + ih }));
    for (const i of dateTicks(days, iw)) axis.append(s("text", { x: x(i), y: H - 6, "text-anchor": "middle" }, fmtDayShort(days[i])));
    svg.append(axis);
    for (const sr of series) {
      const g = s("g", {});
      if (sr.line !== false) {
        const cut = openFrom === undefined || openFrom === null ? days.length : openFrom;
        let d = "", pen = false;
        sr.values.forEach((v, i) => {
          if (i >= cut) return;
          if (v === null || v === undefined) { pen = false; return; }
          d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
          pen = true;
        });
        if (cut < days.length) {
          let dd = "", pen2 = false;
          for (let i = Math.max(0, cut - 1); i < days.length; i++) {
            const v = sr.values[i];
            if (v === null || v === undefined) { pen2 = false; continue; }
            dd += `${pen2 ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
            pen2 = true;
          }
          if (dd) g.append(s("path", { class: "line open", d: dd, style: `stroke:${sr.color};stroke-width:${sr.width || 2}` }));
        }
        if (sr.area && d) {
          const pts = sr.values.map((v, i) => (v === null || v === undefined ? null : [x(i), y(v)])).filter(Boolean);
          if (pts.length > 1) g.append(s("path", { class: "area", style: `fill:${sr.color}`,
            d: `M${pts[0][0]},${m.t + ih}` + pts.map((p) => `L${p[0]},${p[1]}`).join("") + `L${pts[pts.length - 1][0]},${m.t + ih}Z` }));
        }
        g.append(s("path", { class: "line", d, style: `stroke:${sr.color};stroke-width:${sr.width || 2}` }));
      }
      if (sr.dots || days.length < 3) {
        sr.values.forEach((v, i) => {
          if (v === null || v === undefined) return;
          const open = openFrom !== undefined && openFrom !== null && i >= openFrom;
          g.append(s("circle", { class: open ? "dot open" : "dot", cx: x(i), cy: y(v), r: sr.r || 3,
            style: open ? `stroke:${sr.color}` : `fill:${sr.color}` }));
        });
      }
      svg.append(g);
    }
    const cross = s("line", { class: "crosshair", y1: m.t, y2: m.t + ih, visibility: "hidden" });
    svg.append(cross);
    const hit = s("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" });
    svg.append(hit);
    container.replaceChildren(svg);
    const tip = tooltipBox(container);
    const show = (i) => {
      cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
      const open = openFrom !== undefined && openFrom !== null && i >= openFrom;
      fill(tip, el("div", { class: "tt-head" }, fmtDay(days[i], true)),
        ...series.filter((sr) => !sr.hideTip).map((sr) => el("div", { class: "tt-row" },
          el("b", {}, sr.values[i] === null || sr.values[i] === undefined ? "–" : yFormat(sr.values[i])),
          el("span", { class: "key", style: { background: sr.color } }), sr.label)),
        tipExtra ? el("div", { class: "tt-note" }, tipExtra(i)) : null,
        open ? el("div", { class: "tt-note open" }, t("day.open.short")) : null);
      placeTip(tip, container, x(i) * container.clientWidth / W, m.t);
    };
    const hide = () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; };
    let cur = days.length - 1;
    hit.addEventListener("pointermove", (e) => {
      const r = svg.getBoundingClientRect();
      const px = ((e.clientX - r.left) / r.width) * W;
      cur = Math.max(0, Math.min(days.length - 1, Math.round(((px - m.l) / iw) * (days.length - 1))));
      show(cur);
    });
    hit.addEventListener("pointerleave", hide);
    svg.addEventListener("focus", () => show(cur));
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") { cur = Math.max(0, cur - 1); show(cur); e.preventDefault(); }
      if (e.key === "ArrowRight") { cur = Math.min(days.length - 1, cur + 1); show(cur); e.preventDefault(); }
    });
  });
}

/** Daily columns (one hue). */
export function columnChart(container, { days, values, format, height = 170, color = "var(--gilt)", label, isOpen }) {
  container.classList.add("chart");
  responsive(container, (W) => {
    const H = height, m = { l: 40, r: 8, t: 8, b: 24 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const max = Math.max(1e-9, ...values);
    const ticks = niceTicks(max, 3);
    const top = ticks[ticks.length - 1] || 1;
    const band = iw / Math.max(1, days.length);
    const bw = Math.max(1, Math.min(24, band - 2));
    const y = (v) => m.t + ih - (v / top) * ih;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": label || "" });
    const grid = s("g", { class: "grid" });
    for (const tk of ticks) {
      grid.append(s("line", { x1: m.l, x2: W - m.r, y1: y(tk), y2: y(tk) }));
      grid.append(s("text", { x: m.l - 6, y: y(tk) + 4, "text-anchor": "end" }, format(tk)));
    }
    svg.append(grid);
    const axis = s("g", { class: "axis" }, s("line", { x1: m.l, x2: W - m.r, y1: m.t + ih, y2: m.t + ih }));
    for (const i of dateTicks(days, iw)) axis.append(s("text", { x: m.l + band * i + band / 2, y: H - 5, "text-anchor": "middle" }, fmtDayShort(days[i])));
    svg.append(axis);
    const tip = tooltipBox(container);
    days.forEach((d, i) => {
      const v = values[i] || 0;
      const cx = m.l + band * i + band / 2;
      const h = Math.max(v > 0 ? 1.5 : 0, (v / top) * ih);
      const r = Math.min(4, bw / 2, h);
      const x0 = cx - bw / 2, y0 = m.t + ih - h;
      const path = h > 0
        ? `M${x0},${m.t + ih}V${y0 + r}Q${x0},${y0} ${x0 + r},${y0}H${x0 + bw - r}Q${x0 + bw},${y0} ${x0 + bw},${y0 + r}V${m.t + ih}Z`
        : "";
      const open = isOpen ? isOpen(d) : false;
      const g = s("g", { class: open ? "col open" : "col", tabindex: "0", role: "img",
        "aria-label": `${fmtDay(d)}: ${format(v)}${open ? ` (${t("day.open.short")})` : ""}` },
        s("rect", { x: m.l + band * i, y: m.t, width: band, height: ih, fill: "transparent" }),
        path ? s("path", { d: path, style: `fill:${color}` }) : null);
      const show = () => {
        fill(tip, el("div", { class: "tt-head" }, fmtDay(d, true)),
          el("div", { class: "tt-row" }, el("b", {}, format(v)), label || ""),
          open ? el("div", { class: "tt-note open" }, t("day.open.short")) : null);
        placeTip(tip, container, cx * container.clientWidth / W, y0 * container.clientWidth / W - 30);
      };
      g.addEventListener("pointerenter", show);
      g.addEventListener("focus", show);
      g.addEventListener("pointerleave", () => { tip.hidden = true; });
      g.addEventListener("blur", () => { tip.hidden = true; });
      if (container.dataset.clickable) g.addEventListener("click", () => container.dispatchEvent(new CustomEvent("pick", { detail: d })));
      svg.append(g);
    });
    container.replaceChildren(svg, tip);
  });
}

const SEQ = ["var(--seq-0)", "var(--seq-1)", "var(--seq-2)", "var(--seq-3)", "var(--seq-4)", "var(--seq-5)", "var(--seq-6)"];

/** Outlet × day heatmap on the sequential (gilt) ramp. rows: [{label, values, sub, states}]; the state "m" marks a
 *  day the outlet was not collected at all, drawn apart from a day on which it published nothing. */
export function heatmap(container, { days, rows, format, cell = 14, isOpen }) {
  container.classList.add("chart");
  const max = Math.max(1e-9, ...rows.flatMap((r) => r.values.filter((v) => v !== null)));
  const labelW = 150, top = 22;
  const avail = Math.floor((container.clientWidth - labelW - 8) / Math.max(1, days.length)) - 2;
  const cw = Math.max(6, Math.min(days.length <= 14 ? 26 : cell, avail || cell));
  const W = labelW + days.length * (cw + 2) + 4, H = top + rows.length * (cell + 2) + 4;
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "group", style: "max-width:none;width:auto",
    "aria-label": t("narratives.heat") });
  svg.append(s("defs", {}, s("pattern", { id: "hatch", width: 4, height: 4, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" },
    s("line", { x1: 0, y1: 0, x2: 0, y2: 4, style: "stroke:var(--text-3);stroke-width:1" }))));
  const tip = tooltipBox(container);
  const step = (v) => (v === null || v === undefined ? null : v <= 0 ? 0 : 1 + Math.min(5, Math.floor((v / max) * 5.999)));
  const every = Math.max(1, Math.ceil(56 / (cw + 2)));
  for (let i = days.length - 1; i >= 0; i -= every) {
    svg.append(s("text", { x: labelW + i * (cw + 2) + cw / 2, y: 12, "text-anchor": "middle" }, fmtDayShort(days[i])));
  }
  rows.forEach((row, ri) => {
    const yy = top + ri * (cell + 2);
    svg.append(s("text", { x: labelW - 8, y: yy + cell - 3, "text-anchor": "end" }, row.label));
    row.values.forEach((v, i) => {
      const k = step(v);
      const missing = !!(row.states && row.states[i] === "m");
      const open = isOpen ? isOpen(days[i]) : false;
      const what = missing ? t("cov.m.long") : v === null ? t("heat.none") : format(v);
      const rect = s("rect", { x: labelW + i * (cw + 2), y: yy, width: cw, height: cell, rx: 2,
        class: missing ? "cell-missing" : open ? "cell-open" : null,
        style: missing ? "fill:url(#hatch);stroke:var(--rule-2);stroke-width:1"
          : k === null ? "fill:transparent;stroke:var(--rule);stroke-width:1" : `fill:${SEQ[k]}`,
        tabindex: "0", role: "img", "aria-label": `${row.label}, ${fmtDay(days[i])}: ${what}${open ? ` (${t("day.open.short")})` : ""}` });
      const show = () => {
        fill(tip, el("div", { class: "tt-head" }, `${row.label} · ${fmtDay(days[i])}`),
          el("div", { class: "tt-row" }, el("b", {}, what), !missing && row.sub ? row.sub[i] : ""),
          open ? el("div", { class: "tt-note open" }, t("day.open.short")) : null);
        const r = rect.getBoundingClientRect(), c = container.getBoundingClientRect();
        placeTip(tip, container, r.left - c.left + container.scrollLeft, r.top - c.top - 40);
      };
      rect.addEventListener("pointerenter", show);
      rect.addEventListener("focus", show);
      rect.addEventListener("pointerleave", () => { tip.hidden = true; });
      rect.addEventListener("blur", () => { tip.hidden = true; });
      svg.append(rect);
    });
  });
  const wrap = el("div", { class: "heatmap-wrap" }, svg);
  const scale = el("div", { class: "scale" }, "0", el("span", { class: "ramp" }, SEQ.map((c) => el("span", { style: { background: c } }))), format(max),
    el("span", { class: "key-none" }, t("heat.none")), el("span", { class: "key-missing" }, t("cov.m.long")));
  container.replaceChildren(wrap, scale, tip);
}

export function sparkline(values, { width = 110, height = 26, color = "var(--gilt)", label = "", openFrom, gaps = false } = {}) {
  const vals = values.map((v) => (v === null || v === undefined ? (gaps ? null : 0) : v));
  const max = Math.max(1e-9, ...vals.filter((v) => v !== null));
  const x = (i) => (vals.length === 1 ? width / 2 : 2 + (i / (vals.length - 1)) * (width - 6));
  const y = (v) => height - 3 - (v / max) * (height - 6);
  const d = vals.map((v, i) => (v === null ? "" : `${i && vals[i - 1] !== null ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`)).join("");
  let last = vals.length - 1;
  while (last > 0 && vals[last] === null) last--;
  if (vals[last] === null) vals[last] = 0;
  const open = openFrom !== undefined && openFrom !== null && last >= openFrom;
  return s("svg", { class: "spark", viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-label": label },
    s("title", {}, label),
    s("path", { d, fill: "none", style: `stroke:${color};stroke-width:1.5;stroke-linejoin:round;stroke-linecap:round;opacity:.9` }),
    s("circle", { cx: x(last), cy: y(vals[last]), r: 2.5, style: open ? `fill:var(--ink-1);stroke:${color};stroke-width:1.5` : `fill:${color}` }));
}

/** Horizontal bars (HTML). items: [{label, value, title, href, dim}] */
export function barList(container, items, format) {
  const max = Math.max(1e-9, ...items.map((i) => i.value));
  container.replaceChildren(el("ul", { class: "bars" }, items.map((it) => el("li", { class: it.dim ? "dim" : "", title: it.title || "" },
    it.href ? el("a", { class: "lab", href: it.href }, it.label) : el("span", { class: "lab" }, it.label),
    el("span", { class: "track", "aria-hidden": "true" }, el("span", { class: "fill", style: { width: `${(it.value / max) * 100}%`, ...(it.color ? { background: it.color } : {}) } })),
    el("span", { class: "val" }, format(it.value))))));
}

// ── Export: a plate's chart as an SVG or PNG file, with its title, legend and source ─────────────────────
const STYLED = ["fill", "fill-opacity", "stroke", "stroke-width", "stroke-dasharray", "stroke-opacity", "stroke-linecap",
  "stroke-linejoin", "opacity", "visibility", "font-family", "font-size", "font-weight", "font-style"];

/** Lines of at most `max` characters, broken between words. */
export function wrapText(text, max) {
  const lines = [];
  let cur = "";
  for (const w of String(text).split(/\s+/).filter(Boolean)) {
    if (cur && cur.length + 1 + w.length > max) { lines.push(cur); cur = w; } else cur = cur ? `${cur} ${w}` : w;
  }
  if (cur) lines.push(cur);
  return lines;
}

/** The chart in `chartNode` (its one <svg>) as a standalone SVG document: the styles the page gives it written
 *  in, the plate's title and legend above it, and the source with the day it was made below. */
export function exportSvg(plate, chartNode, stamp, heading) {
  const src = chartNode.querySelector("svg");
  if (!src) return null;
  const [, , W, H] = (src.getAttribute("viewBox") || `0 0 ${src.width.baseVal.value} ${src.height.baseVal.value}`).split(/\s+/).map(Number);
  const clone = src.cloneNode(true);
  const a = [src, ...src.querySelectorAll("*")], b = [clone, ...clone.querySelectorAll("*")];
  a.forEach((node, i) => {
    const cs = getComputedStyle(node);
    b[i].setAttribute("style", STYLED.map((p) => `${p}:${cs.getPropertyValue(p)}`).join(";"));
    b[i].removeAttribute("class");
  });
  for (const n of clone.querySelectorAll("rect[fill=transparent]")) n.remove();
  const pcs = getComputedStyle(plate);
  let bg = pcs.backgroundColor;
  if (!bg || bg === "rgba(0, 0, 0, 0)" || bg === "transparent") bg = getComputedStyle(document.body).backgroundColor;
  const ink = pcs.color, faint = getComputedStyle(plate.querySelector(".plate-sub") || plate).color;
  const font = getComputedStyle(document.body).fontFamily.replace(/"/g, "'");
  const title = heading || plate.querySelector(".plate-title")?.textContent || "";
  const sub = (plate.querySelector(".plate-sub")?.textContent || "").split(/(?<=[.!?])\s+/)[0];
  const legend = [...(chartNode.previousElementSibling?.classList.contains("legend") ? chartNode.previousElementSibling.querySelectorAll(".item") : [])]
    .map((it) => ({ color: getComputedStyle(it.querySelector(".key")).backgroundColor, label: it.textContent.trim() }));
  const pad = 16, width = Math.max(W + pad, 360);
  const titleLines = wrapText(title, Math.floor((width - 2 * pad) / 8.5));
  const subLines = sub ? wrapText(sub, Math.floor((width - 2 * pad) / 6.5)) : [];
  let y = pad + 14;
  const out = s("svg", { width, height: 0 });
  out.append(s("rect", { width: "100%", height: "100%", fill: bg }));
  for (const line of titleLines) { out.append(s("text", { x: pad, y, style: `font:600 16px ${font};fill:${ink}` }, line)); y += 20; }
  for (const line of subLines) { out.append(s("text", { x: pad, y: y - 2, style: `font:12px ${font};fill:${faint}` }, line)); y += 16; }
  if (legend.length) {
    let x = pad;
    y += 4;
    for (const it of legend) {
      out.append(s("rect", { x, y: y - 9, width: 14, height: 3, fill: it.color }));
      out.append(s("text", { x: x + 19, y: y - 4, style: `font:12px ${font};fill:${ink}` }, it.label));
      x += 30 + it.label.length * 6.5;
      if (x > width - 120) { x = pad; y += 16; }
    }
    y += 10;
  }
  clone.setAttribute("x", 0);
  clone.setAttribute("y", y);
  clone.setAttribute("width", W);
  clone.setAttribute("height", H);
  clone.removeAttribute("tabindex");
  out.append(clone);
  y += H + 18;
  out.append(s("text", { x: pad, y, style: `font:11px ${font};fill:${faint}` }, stamp));
  y += pad - 4;
  out.setAttribute("height", y);
  out.setAttribute("viewBox", `0 0 ${width} ${y}`);
  return { svg: new XMLSerializer().serializeToString(out), width, height: y };
}

/** The exported SVG drawn at twice its size, as a PNG. */
function toPng({ svg, width, height }) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement("canvas");
      c.width = width * 2; c.height = height * 2;
      const g = c.getContext("2d");
      g.scale(2, 2);
      g.drawImage(img, 0, 0);
      c.toBlob((b) => (b ? resolve(b) : reject(new Error("png"))), "image/png");
    };
    img.onerror = reject;
    img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  });
}

/** "Download: SVG · PNG" in a plate's tools, for the chart in `chartNode`. */
export function withExport(plate, chartNode, name, save, stamp, heading) {
  const tools = plate.querySelector(".plate-tools");
  if (!tools) return;
  const day = new Date().toISOString().slice(0, 10);
  const file = (ext) => `eurus-${name}-${day}.${ext}`;
  const go = async (ext) => {
    if (chartNode.hidden) return;
    const x = exportSvg(plate, chartNode, stamp(), heading?.());
    if (!x) return;
    save(file(ext), ext === "svg" ? new Blob([x.svg], { type: "image/svg+xml" }) : await toPng(x));
  };
  const btn = (ext) => el("button", { class: "linkish", type: "button", "aria-label": t("export.as", { fmt: ext.toUpperCase() }) },
    ext.toUpperCase());
  const svgB = btn("svg"), pngB = btn("png");
  svgB.addEventListener("click", () => go("svg"));
  pngB.addEventListener("click", () => go("png").catch((e) => console.error(e)));
  tools.append(el("span", { class: "export" }, `${t("export.label")} `, svgB, " · ", pngB));
}
