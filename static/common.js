// Shared by every page: API calls, formatting, small bits of rendering.

async function api(path, options = {}) {
  const init = { method: options.method || "GET", headers: {} };
  if (options.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  const r = await fetch(path, init);
  let data = null;
  try { data = await r.json(); } catch (e) { data = {}; }
  if (!r.ok) {
    const err = new Error(data.error || data.detail || `HTTP ${r.status}`);
    err.status = r.status;
    throw err;
  }
  return data;
}

const $ = (sel, root = document) => root.querySelector(sel);

// Polled regions: morph the old markup into the new (idiomorph, loaded before this file on pages that poll), so
// unchanged elements stay the same elements and a click, a focus or a selection isn't lost. A <details> keeps
// whatever open state the reader gave it.
function setHtml(el, html) {
  if (typeof el === "string") el = $(el);
  if (el._html === html) return;
  el._html = html;
  if (typeof Idiomorph === "undefined") { el.innerHTML = html; return; }
  Idiomorph.morph(el, html, {
    morphStyle: "innerHTML",
    callbacks: { beforeAttributeUpdated: (name, node) => !(name === "open" && node.tagName === "DETAILS") },
  });
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function pct(x, digits = 1) { return x == null ? "–" : (x * 100).toFixed(digits) + "%"; }

function clock(t) { return t ? new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "–"; }

function clockSec(t) { return t ? new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "–"; }

function duration(seconds) {
  if (seconds == null) return "–";
  seconds = Math.max(0, Math.round(seconds));
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0");
}

// Server time minus local time, so countdowns are right even if this machine's clock is off
let clockSkew = 0;
function syncClock(serverNow) { if (serverNow) clockSkew = serverNow - Date.now() / 1000; }
function now() { return Date.now() / 1000 + clockSkew; }

// What the clock says for a game: time left in setup or play, and the game day
function timeLeft(c) {
  if (c.status === "setup") return duration(c.setup_ends_at - now()) + " of setup left";
  if (c.status === "preparing") return "preparing your agents";
  if (c.status === "play") return duration(c.play_ends_at - now()) + " left";
  if (c.status === "analysing") return "final analysis running";
  return "ended";
}

// Days are counted from 1: the first day of the consultation is day 1, and its last is day `days`
function dayNumber(d, days = Infinity) { return Math.max(1, Math.min(days, Math.floor(d) + 1)); }

function gameDay(c) {
  if (!c.play_started_at) return null;
  const t = Math.min(now(), c.play_ends_at);
  return Math.max(0, Math.min(c.days, (t - c.play_started_at) / (c.play_ends_at - c.play_started_at) * c.days));
}

// A series across runs as a tiny line; null where there's no value
function sparkline(values, width = 120, height = 28, label = "across runs") {
  const pts = values.map((v, i) => [i, v]).filter(([, v]) => v != null);
  if (!pts.length) return "";
  const max = Math.max(...values.filter(v => v != null), 0.01);
  const x = i => values.length === 1 ? width / 2 : 3 + i * (width - 6) / (values.length - 1);
  const y = v => height - 3 - v / max * (height - 6);
  const line = pts.map(([i, v]) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const [li, lv] = pts[pts.length - 1];
  return `<svg class="spark" viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(label)}">
    <polyline points="${line}"/><circle cx="${x(li)}" cy="${y(lv)}" r="2.5"/></svg>`;
}

// One theme: label, sparkline of its share across runs, share with a bar scaled to the largest
function themeHtml(t, max) {
  const position = t.position ? ` <span class="pill">${esc(t.position)}</span>` : "";
  return `<div class="theme">
    <div><span class="label">${esc(t.label)}</span> ${t.new ? '<span class="pill">new</span>' : ""}${position}</div>
    <div class="spark-cell">${sparkline(t.history || [], 120, 28, "share across runs")}</div>
    <div class="num">${pct(t.share)}${t.count != null ? ` <span class="muted small">(${t.count})</span>` : ""}
      <div class="bar"><div style="width:${(t.share / (max || 1) * 100).toFixed(1)}%"></div></div></div>
    <div class="desc">${esc(t.description)}</div>
  </div>`;
}

// The themes, one line each: label, change since the last analysis, share across runs, share now. Click for the
// description.
function compactThemesHtml(themes) {
  if (!themes.length) return '<p class="muted">No themes yet: the first analysis hasn\'t run.</p>';
  const max = Math.max(...themes.map(t => t.share), 0.01);
  return themes.map(t => {
    const h = t.history || [], prev = h.length > 1 ? h[h.length - 2] : null;
    const change = (t.new ? ' <span class="pill">new</span>' : prev == null ? "" : changeHtml(t.share - prev))
      + (t.position ? ` <span class="pill">${esc(t.position)}</span>` : "");
    return `<details class="theme compact"><summary><span class="theme-row">
        <span><span class="label">${esc(t.label)}</span>${change}</span>
        <span class="spark-cell">${sparkline(h, 120, 20, "share across runs")}</span>
        <span class="num">${pct(t.share)}<span class="bar"><span style="width:${(t.share / max * 100).toFixed(1)}%"></span></span></span>
      </span></summary><p class="desc small">${esc(t.description)}</p></details>`;
  }).join("");
}

function changeHtml(d) {
  const pts = Math.abs(d * 100);
  if (pts < 0.05) return ' <span class="change muted small" title="no change since the last analysis">–</span>';
  const up = d > 0;
  return ` <span class="change small" title="${up ? "up" : "down"} ${pts.toFixed(1)} points since the last analysis">${up ? "▲" : "▼"} ${pts.toFixed(1)}</span>`;
}

function themesHtml(themes) {
  if (!themes.length) return '<p class="muted">No themes yet: the first analysis hasn\'t run.</p>';
  const max = Math.max(...themes.map(t => t.share), 0.01);
  return themes.map(t => themeHtml(t, max)).join("");
}

function eventsHtml(events, days) {
  if (!events.length) return '<p class="muted">Nothing in the news yet.</p>';
  return `<ul class="events">${events.slice().reverse().map(e =>
    `<li><span class="muted small">Day ${dayNumber(e.day, days)}</span> <strong>${esc(e.title)}</strong><br>${esc(e.text)}</li>`).join("")}</ul>`;
}

function stanceText(stance) { return stance === "for" ? "in favour" : "against"; }

function wordCount(s) { return (s.trim().match(/\S+/g) || []).length; }

// ---------------------------------------------------------------- the consultation header (player pages)
// The context, the question and the time left in this stage, in black at the top of the page. Once it has scrolled
// away, a one-line bar with the question and the time stays at the top; clicking it shows the whole header over the
// page, and clicking again or scrolling closes it. Call consultation(scenario, clock) on every load.

let consult = null;

function consultTime(c) {
  if (!c) return "";
  if (c.status === "setup") return `<strong>${duration(c.setup_ends_at - now())} remaining</strong>`;
  if (c.status === "preparing") return "<strong>Preparing agents…</strong>";
  if (c.status === "play") return `Day ${dayNumber(gameDay(c), c.days)} of ${c.days}, <strong>${duration(c.play_ends_at - now())} remaining</strong>`;
  if (c.status === "analysing") return "<strong>Analysing consultation...</strong>";
  return "<strong>Results</strong>";
}

function consultInner(more) {
  return `<div class="consult-cols ${more ? "consult-more" : ""}"><div><h2>Consultation</h2><p class="prose consult-context"></p></div>
      <div class="consult-aside"></div></div>
    <div class="consult-line"><p class="consult-q"></p><p class="consult-time"></p></div>`;
}

// A second column beside the description (the play page puts the themes there); empty leaves one column
function consultAside(html) {
  if (!consult) return;
  for (const el of [consult.header, consult.bar]) {
    setHtml($(".consult-aside", el), html);
    el.classList.toggle("has-aside", !!html);
  }
}

// Show the whole consultation section: scroll up to it if it's near, otherwise open the bar over the page
function consultShow() {
  if (!consult) return;
  if (!consult.bar.hidden) consult.setOpen(true);
  else consult.header.scrollIntoView({ behavior: "smooth" });
}

// The consultation section and its bar go first on the page, or after `after`; `fixedAbove` is a bar that stays
// at the top of the screen above them (the facilitator's), so the one-line bar shows once the section is behind it
function consultation(scenario, clock, after = null, fixedAbove = null) {
  if (!consult) {
    const header = document.createElement("header");
    header.className = "consult";
    header.setAttribute("aria-label", "The consultation");
    header.innerHTML = consultInner(false);
    const bar = document.createElement("div");
    bar.className = "consult-bar";
    bar.hidden = true;
    bar.setAttribute("role", "button");
    bar.tabIndex = 0;
    bar.setAttribute("aria-expanded", "false");
    bar.title = "Show the consultation in full";
    bar.innerHTML = consultInner(true);
    if (after) after.after(header, bar); else document.body.prepend(header, bar);
    consult = { header, bar, clock: null, openedAt: 0 };

    const setOpen = on => {
      bar.classList.toggle("open", on);
      bar.setAttribute("aria-expanded", String(on));
      bar.title = on ? "Close" : "Show the consultation in full";
      consult.openedAt = scrollY;
    };
    consult.setOpen = setOpen;
    // Clicking the bar opens and closes it, except clicks on things inside it (a theme to open, a link)
    bar.addEventListener("click", e => { if (!e.target.closest(".consult-aside, a, button")) setOpen(!bar.classList.contains("open")); });
    bar.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); bar.click(); } });
    addEventListener("scroll", () => { if (bar.classList.contains("open") && Math.abs(scrollY - consult.openedAt) > 8) setOpen(false); },
      { passive: true });
    new IntersectionObserver(([e]) => {
      bar.hidden = e.isIntersecting;
      if (e.isIntersecting) setOpen(false);
    }, { rootMargin: `-${fixedAbove?.offsetHeight || 0}px 0px 0px 0px` }).observe(header);
    setInterval(consultTick, 1000);
  }
  for (const el of [consult.header, consult.bar]) {
    $(".consult-context", el).textContent = scenario.context;
    $(".consult-q", el).textContent = scenario.question;
  }
  consult.clock = clock;
  consultTick();
}

function consultTick() {
  const html = consultTime(consult.clock);
  for (const el of [consult.header, consult.bar]) { const t = $(".consult-time", el); if (t.innerHTML !== html) t.innerHTML = html; }
}
