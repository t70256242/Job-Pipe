// Core helpers. The rule: text from job adverts is never parsed as HTML.
// Everything is built with createElement/textContent, so there is no innerHTML anywhere.

export const state = { csrf: "", about: {}, config: null, nav: null };

const SVG_NS = "http://www.w3.org/2000/svg";
const ICONS = {
  dashboard: "M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z",
  target: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 18a6 6 0 1 0 0-12 6 6 0 0 0 0 12zM12 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4z",
  briefcase: "M3 7h18v13H3zM8 7V4h8v3M3 13h18",
  play: "M6 4l14 8-14 8z",
  file: "M14 3H6v18h12V7zM14 3v4h4M9 13h6M9 17h6",
  mail: "M3 5h18v14H3zM3 7l9 7 9-7",
  database: "M12 3c4.4 0 8 1.3 8 3s-3.6 3-8 3-8-1.3-8-3 3.6-3 8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
  gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
  check: "M4 12l5 5L20 6", x: "M6 6l12 12M18 6L6 18", plus: "M12 5v14M5 12h14", trash: "M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3",
  copy: "M8 8h12v12H8zM4 16V4h12", download: "M12 3v12M7 10l5 5 5-5M4 21h16", ext: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6",
  refresh: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7", search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-5-5",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v3M12 20v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M1 12h3M20 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1",
  moon: "M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z", shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z", alert: "M12 3l10 18H2zM12 10v5M12 18v.5",
  info: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 16v-5M12 8v.5", edit: "M4 20h4L19 9l-4-4L4 16zM14 6l4 4", copy2: "M9 9h11v11H9zM5 15V5h10",
  power: "M12 3v9M6.4 6.4a8 8 0 1 0 11.2 0", wand: "M5 19L19 5M15 3v4M13 5h4M19 11v4M17 13h4M7 3v2M6 4h2",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0",
};

export function icon(name, size = 18) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.9");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("d", ICONS[name] || ICONS.info);
  svg.appendChild(path);
  return svg;
}

// Only these URL schemes may ever become a link target.
export function safeHref(url) {
  try {
    const u = new URL(String(url), window.location.origin);
    return ["http:", "https:", "mailto:"].includes(u.protocol) ? u.href : null;
  } catch { return null; }
}

/** h("div", {class:"x", onclick: fn}, "text", child, [more]) */
export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "href" && typeof v === "string" && /^#\/[a-z]/.test(v)) el.setAttribute("href", v); // in-app route
    else if (k === "href") { const s = safeHref(v); if (s) { el.setAttribute("href", s); if (s.startsWith("http")) { el.setAttribute("target", "_blank"); el.setAttribute("rel", "noopener noreferrer"); } } }
    else if (k === "style") el.style.cssText = String(v); // CSSOM is allowed under a strict CSP; the attribute is not
    else if (k === "value") el.value = v;
    else if (k === "checked" || k === "disabled" || k === "selected" || k === "hidden") el[k] = !!v;
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  append(el, kids);
  return el;
}
function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k === null || k === undefined || k === false) continue;
    el.appendChild(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}
export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
export function mount(el, ...kids) { clear(el); append(el, kids); return el; }

// ------------------------------------------------------------------ api
export class ApiErr extends Error { constructor(msg, status) { super(msg); this.status = status; } }

export async function api(method, path, body) {
  const opts = { method, headers: { Accept: "application/json" }, credentials: "same-origin" };
  if (method !== "GET") { opts.headers["Content-Type"] = "application/json"; opts.headers["X-CSRF-Token"] = state.csrf; opts.body = JSON.stringify(body ?? {}); }
  let res;
  try { res = await fetch(path, opts); } catch { throw new ApiErr("Cannot reach the local server. Is it still running?", 0); }
  let data = null;
  try { data = await res.json(); } catch { /* non-JSON */ }
  if (!res.ok) {
    if (res.status === 401) { showSignedOut(); }
    throw new ApiErr((data && data.error) || "Request failed (" + res.status + ")", res.status);
  }
  return data;
}
export const get = (p) => api("GET", p);
export const post = (p, b) => api("POST", p, b);
export const put = (p, b) => api("PUT", p, b);

function showSignedOut() {
  const root = document.getElementById("app");
  mount(root, h("div", { class: "modal", style: "position:static;transform:none;margin:15vh auto" }, h("h2", { text: "Session ended" }), h("p", { class: "muted", text: "Run `python -m jobpipe ui` again and open the new link." })));
}

export async function fileToBase64(file) {
  const buf = new Uint8Array(await file.arrayBuffer());
  let bin = "";
  for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  return btoa(bin);
}

// ------------------------------------------------------------------ feedback
export function toast(message, kind = "") {
  const box = document.getElementById("toasts");
  const t = h("div", { class: "toast " + kind, role: "status" }, icon(kind === "bad" ? "alert" : kind === "good" ? "check" : "info", 16), h("div", { text: message }));
  box.appendChild(t);
  setTimeout(() => t.remove(), kind === "bad" ? 7000 : 3600);
}
export const fail = (e) => toast(e && e.message ? e.message : String(e), "bad");

export function overlay(build, { wide = false, drawer = false, onClose } = {}) {
  const prevFocus = document.activeElement;
  const scrim = h("div", { class: "scrim" });
  const panel = h("div", { class: (drawer ? "drawer" : "modal" + (wide ? " wide" : "")), role: "dialog", "aria-modal": "true", tabindex: "-1" });
  const close = () => { scrim.remove(); panel.remove(); document.removeEventListener("keydown", onKey); if (prevFocus && prevFocus.focus) prevFocus.focus(); if (onClose) onClose(); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  scrim.addEventListener("click", close);
  document.addEventListener("keydown", onKey);
  append(panel, [build(close)]);
  document.body.append(scrim, panel);
  panel.focus();
  return close;
}

export function confirmDialog({ title, message, confirmLabel = "Confirm", danger = false }) {
  return new Promise((resolve) => {
    let done = false;
    overlay((close) => {
      const finish = (v) => { if (!done) { done = true; resolve(v); } close(); };
      return h("div", {}, h("h2", { text: title }), h("p", { class: "muted mt", text: message }),
        h("div", { class: "row mt-lg", style: "justify-content:flex-end" },
          h("button", { class: "btn", onclick: () => finish(false), text: "Cancel" }),
          h("button", { class: "btn " + (danger ? "danger" : "primary"), onclick: () => finish(true), text: confirmLabel })));
    }, { onClose: () => { if (!done) { done = true; resolve(false); } } });
  });
}

// ------------------------------------------------------------------ form bits
export function field(label, control, help) {
  return h("label", { class: "f" }, label, control, help ? h("span", { class: "help", text: help }) : null);
}
export function textInput(value, { type = "text", placeholder = "", onInput, list } = {}) {
  const el = h("input", { type, value: value ?? "", placeholder, autocomplete: "off", spellcheck: "false" });
  if (onInput) el.addEventListener("input", () => onInput(el.value));
  return el;
}
export function textArea(value, { rows = 4, placeholder = "", code = false, onInput } = {}) {
  const el = h("textarea", { rows, placeholder, class: code ? "code" : "", spellcheck: code ? "false" : "true" });
  el.value = value ?? "";
  if (onInput) el.addEventListener("input", () => onInput(el.value));
  return el;
}
export function selectInput(options, value, onChange) {
  const el = h("select", {}, options.map((o) => { const [v, l] = Array.isArray(o) ? o : [o, o]; return h("option", { value: v, selected: String(v) === String(value) }, l); }));
  if (onChange) el.addEventListener("change", () => onChange(el.value));
  return el;
}
export function toggle(checked, onChange, label) {
  const input = h("input", { type: "checkbox", checked: !!checked, "aria-label": label || "toggle" });
  input.addEventListener("change", () => onChange(input.checked));
  return h("span", { class: "switch" }, input, h("i"));
}
export function checkbox(label, checked, onChange) {
  const input = h("input", { type: "checkbox", checked: !!checked });
  input.addEventListener("change", () => onChange(input.checked));
  return h("label", { class: "check" }, input, label);
}

/** Tag/chip list editor. `value` is an array; calls onChange(newArray). */
export function chips(value, onChange, { placeholder = "Type and press Enter", lower = false } = {}) {
  let items = [...(value || [])];
  const wrap = h("div", { class: "chips" });
  const input = h("input", { type: "text", placeholder, "aria-label": placeholder, autocomplete: "off" });
  const render = () => {
    clear(wrap);
    items.forEach((it, i) => wrap.appendChild(h("span", { class: "chip" }, it, h("button", { type: "button", "aria-label": "Remove " + it, onclick: () => { items.splice(i, 1); render(); onChange([...items]); } }, icon("x", 12)))));
    wrap.appendChild(input);
  };
  const add = (raw) => {
    const parts = raw.split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
    let changed = false;
    for (let p of parts) { if (lower) p = p.toLowerCase(); if (!items.some((x) => x.toLowerCase() === p.toLowerCase())) { items.push(p); changed = true; } }
    input.value = "";
    if (changed) { render(); onChange([...items]); input.focus(); }
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(input.value); }
    else if (e.key === "Backspace" && !input.value && items.length) { items.pop(); render(); onChange([...items]); input.focus(); }
  });
  input.addEventListener("blur", () => { if (input.value.trim()) add(input.value); });
  input.addEventListener("paste", (e) => { const t = (e.clipboardData || window.clipboardData).getData("text"); if (/[\n,]/.test(t)) { e.preventDefault(); add(t); } });
  render();
  return wrap;
}

// ------------------------------------------------------------------ display
const STATUS_TONE = { new: "info", shortlisted: "accent", packet_ready: "accent", applied: "warn", replied: "good", interview: "good", offer: "good", rejected: "bad", skipped: "" };
export const statusBadge = (s) => h("span", { class: "badge " + (STATUS_TONE[s] ?? ""), text: (s || "").replace("_", " ") });
const VISA = { sponsors: ["good", "Sponsors"], no_sponsorship: ["bad", "No sponsorship"], mixed: ["warn", "Mixed"], unknown: ["", "Unknown"], neutral: ["", "Neutral"] };
export const visaBadge = (v) => { const [tone, label] = VISA[v] || ["", v || "Unknown"]; return h("span", { class: "badge " + tone, text: label }); };
export const scoreBox = (n) => h("span", { class: "score " + (n >= 70 ? "hi" : n >= 45 ? "mid" : "lo"), text: Math.round(n) });
export function ago(iso) {
  if (!iso) return "never";
  const t = Date.parse(iso); if (Number.isNaN(t)) return iso;
  const s = Math.max(1, Math.floor((Date.now() - t) / 1000));
  for (const [n, u] of [[86400, "day"], [3600, "hour"], [60, "minute"]]) if (s >= n) { const k = Math.floor(s / n); return k + " " + u + (k > 1 ? "s" : "") + " ago"; }
  return "just now";
}
export const shortDate = (iso) => (iso || "").slice(0, 10);
export const empty = (title, text, action) => h("div", { class: "empty" }, h("div", { class: "big", text: title }), h("div", { text }), action ? h("div", { class: "mt" }, action) : null);
export const spinner = () => h("span", { class: "spin", role: "status", "aria-label": "Working" });
export function loading() { return h("div", { class: "col" }, h("div", { class: "skeleton", style: "width:40%;height:22px" }), h("div", { class: "skeleton" }), h("div", { class: "skeleton", style: "width:80%" })); }

export function download(filename, text, mime = "text/plain") {
  const url = URL.createObjectURL(new Blob([text], { type: mime + ";charset=utf-8" }));
  const a = h("a", { download: filename }); a.href = url; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied", "good"); } catch { toast("Copy blocked by the browser; select the text instead", "bad"); }
}
export const debounce = (fn, ms = 400) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
export const deepClone = (o) => JSON.parse(JSON.stringify(o));

// ------------------------------------------------------------------ tasks (shared)
export async function runTask(command, params, { title } = {}) {
  let task = await post("/api/tasks", { command, params });
  return new Promise((resolve) => {
    const out = h("div", { class: "console", role: "log", "aria-live": "off" });
    const status = h("span", { class: "badge info" }, spinner(), " running");
    const cancel = h("button", { class: "btn sm danger", onclick: () => post("/api/tasks/" + task.id + "/cancel", {}).catch(fail), text: "Cancel" });
    let since = 0, stopped = false;
    const close = overlay((closeFn) => h("div", {},
      h("div", { class: "row" }, h("h2", { text: title || command }), status, h("span", { class: "right" }), cancel),
      h("p", { class: "muted small mono mt", text: task.display }),
      h("div", { class: "mt" }, out),
      h("div", { class: "row mt", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: closeFn, text: "Close" }))), { wide: true, onClose: () => { stopped = true; resolve(task); } });
    const tick = async () => {
      if (stopped) return;
      try {
        const v = await get("/api/tasks/" + task.id + "?since=" + since);
        since = v.next;
        for (const line of v.lines) out.appendChild(h("div", { class: /error|traceback|failed/i.test(line) ? "err" : "", text: line || " " }));
        if (v.lines.length) out.scrollTop = out.scrollHeight;
        if (v.status !== "running") {
          clear(status); status.className = "badge " + (v.status === "done" ? "good" : "bad"); status.textContent = v.status; cancel.remove();
          if (v.truncated) out.appendChild(h("div", { class: "dim", text: "(output truncated)" }));
          task = v; document.dispatchEvent(new CustomEvent("jobpipe:task-finished", { detail: v })); return;
        }
      } catch (e) { fail(e); return; }
      setTimeout(tick, 700);
    };
    tick();
    void close;
  });
}

export function pageHead(title, subtitle, ...actions) {
  return h("div", { class: "page-head" }, h("div", { class: "grow" }, h("h1", { text: title }), subtitle ? h("p", { text: subtitle }) : null), h("div", { class: "row wrap" }, actions));
}
export function tabs(items, active, onSelect) {
  const bar = h("div", { class: "tabs", role: "tablist" });
  items.forEach(([key, label]) => bar.appendChild(h("button", { role: "tab", "aria-selected": String(key === active), onclick: () => onSelect(key), text: label })));
  return bar;
}
