import { api, get, post, state, h, mount, icon, toast, fail, confirmDialog, clear, loading } from "./core.js";
import * as dashboard from "./dashboard.js";
import * as roles from "./roles.js";
import * as jobs from "./jobs.js";
import * as run from "./run.js";
import * as resume from "./resume.js";
import * as letter from "./letter.js";
import * as sources from "./sources.js";
import * as settings from "./settings.js";

const PAGES = [
  ["dashboard", "Dashboard", "dashboard", dashboard, "Overview"],
  ["roles", "Roles", "target", roles, "Overview"],
  ["jobs", "Jobs", "briefcase", jobs, "Overview"],
  ["run", "Run", "play", run, "Pipeline"],
  ["sources", "Sources & data", "database", sources, "Pipeline"],
  ["resume", "Resume studio", "file", resume, "Documents"],
  ["letter", "Cover letters", "mail", letter, "Documents"],
  ["settings", "Settings", "gear", settings, "System"],
];

let cleanup = null;
let content, navEl, titleEl;

function parseHash() {
  const raw = window.location.hash.replace(/^#\/?/, "");
  const [name, qs] = raw.split("?");
  return { name: PAGES.some((p) => p[0] === name) ? name : "dashboard", params: Object.fromEntries(new URLSearchParams(qs || "")) };
}
export function go(name, params) {
  const qs = params && Object.keys(params).length ? "?" + new URLSearchParams(params).toString() : "";
  window.location.hash = "#/" + name + qs;
}
window.jobpipeGo = go;

async function route() {
  const { name, params } = parseHash();
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  const page = PAGES.find((p) => p[0] === name);
  titleEl.textContent = page[1];
  document.title = page[1] + " · jobpipe";
  for (const a of navEl.querySelectorAll("a")) { if (a.dataset.page === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); }
  mount(content, loading());
  try {
    const result = await page[3].render(content, params, { go });
    if (typeof result === "function") cleanup = result;
  } catch (e) {
    mount(content, h("div", { class: "alert bad" }, icon("alert"), h("div", {}, h("b", { text: "This page could not load. " }), e.message || String(e))));
  }
  window.scrollTo(0, 0);
}

function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("jp-theme", t); } catch { /* storage may be blocked */ }
}

function shell() {
  let group = "";
  navEl = h("nav", { class: "nav", "aria-label": "Main" });
  for (const [key, label, ic, , grp] of PAGES) {
    if (grp !== group) { group = grp; navEl.appendChild(h("div", { class: "nav-group", text: grp })); }
    navEl.appendChild(h("a", { href: "#/" + key, "data-page": key }, icon(ic), h("span", { text: label }), key === "dashboard" ? h("b", { id: "due-badge", class: "count", hidden: true }) : null));
  }
  titleEl = h("b", { id: "page-title" });
  const themeBtn = h("button", { class: "btn ghost icon", "aria-label": "Toggle dark mode", onclick: () => applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark") }, icon("moon"));
  const quit = h("button", { class: "btn ghost", onclick: async () => {
    if (!(await confirmDialog({ title: "Stop the control panel?", message: "The local server shuts down. Start it again with python -m jobpipe ui.", confirmLabel: "Stop", danger: true }))) return;
    try { await post("/api/shutdown", {}); } catch { /* connection closes */ }
    mount(document.getElementById("app"), h("div", { class: "modal", style: "position:static;transform:none;margin:15vh auto" }, h("h2", { text: "Stopped" }), h("p", { class: "muted", text: "You can close this tab." })));
  } }, icon("power"), h("span", { class: "label", text: "Quit" }));
  content = h("main", { class: "content", id: "main" });
  const taskPill = h("span", { id: "task-pill", class: "badge info", hidden: true });
  mount(document.getElementById("app"), h("div", { class: "shell" },
    h("aside", { class: "side" },
      h("div", { class: "brand" }, h("div", { class: "brand-mark" }, icon("check", 20)), h("div", {}, h("b", { text: "jobpipe" }), h("span", { text: "Job search control panel" }))),
      navEl,
      h("div", { class: "side-foot" }, h("div", { class: "small faint label", id: "side-note" }), quit)),
    h("div", { class: "main" }, h("header", { class: "topbar" }, titleEl, taskPill, h("span", { class: "right" }), themeBtn), content)));
}

async function pollTaskPill() {
  const pill = document.getElementById("task-pill");
  if (!pill) return;
  try {
    const cat = await get("/api/tasks/catalog");
    const running = cat.recent.find((t) => t.status === "running");
    pill.hidden = !running;
    if (running) mount(pill, h("span", { class: "spin" }), " " + running.command + " running");
  } catch { /* ignore */ }
}

async function boot() {
  const saved = (() => { try { return localStorage.getItem("jp-theme"); } catch { return null; } })();
  applyTheme(saved || (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  try {
    const session = await get("/api/session");
    state.csrf = session.csrf;
    state.config = session;
    state.about = await get("/api/about");
  } catch (e) {
    mount(document.getElementById("app"), h("div", { class: "modal", style: "position:static;transform:none;margin:15vh auto" }, h("h2", { text: "Not signed in" }), h("p", { class: "muted", text: "Open the one-time link printed in your terminal." })));
    return;
  }
  shell();
  document.getElementById("side-note").textContent = "v" + state.about.version + " · " + state.about.root;
  window.addEventListener("hashchange", route);
  document.addEventListener("jobpipe:task-finished", pollTaskPill);
  setInterval(pollTaskPill, 5000);
  if (!window.location.hash) window.location.hash = "#/dashboard"; else route();
}
boot();
