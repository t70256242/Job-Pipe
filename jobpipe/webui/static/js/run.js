import { get, post, h, mount, icon, overlay, confirmDialog, empty, fail, toast, pageHead, field, textInput, selectInput, checkbox, runTask, fileToBase64, ago, loading, clear } from "./core.js";

const GROUP_ORDER = ["Run", "Write", "Insight", "Health", "Data"];
const GROUP_NOTE = {
  Run: "The everyday pipeline.", Write: "Documents for the jobs you are chasing.", Insight: "Reports and reminders.",
  Health: "Check that everything is set up properly.", Data: "Imports and clean-up. Some of these delete data.",
};

export async function render(root, params, { go }) {
  const data = await get("/api/tasks/catalog");
  const recent = h("div");
  const drawRecent = (items) => {
    if (!items.length) { mount(recent, h("p", { class: "muted", text: "Nothing has run in this session yet." })); return; }
    mount(recent, h("div", { class: "list" }, items.slice(0, 12).map((t) => h("div", { class: "item-click", onclick: () => viewTask(t.id, t.display) },
      h("span", { class: "badge " + (t.status === "done" ? "good" : t.status === "running" ? "info" : "bad"), text: t.status }),
      h("div", { class: "grow mono small trunc", text: t.display }), h("span", { class: "muted small", text: ago(new Date(t.started * 1000).toISOString()) })))));
  };
  drawRecent(data.recent);
  const refresh = async () => drawRecent((await get("/api/tasks/catalog")).recent);
  document.addEventListener("jobpipe:task-finished", refresh);

  const groups = GROUP_ORDER.map((g) => {
    const items = data.catalog.filter((c) => c.group === g);
    return items.length ? h("section", {}, h("div", { class: "section-title" }, h("h2", { text: g }), h("span", { class: "muted small", text: GROUP_NOTE[g] })),
      h("div", { class: "grid auto" }, items.map((c) => taskCard(c, refresh)))) : null;
  });
  mount(root, h("div", { class: "col gap-lg" }, pageHead("Run", "Every pipeline command, with safe forms. Output streams live."),
    h("div", { class: "alert info" }, icon("info"), h("div", { text: "One task runs at a time. They use the same commands as python -m jobpipe, so results match the command line." })),
    groups, h("section", {}, h("div", { class: "section-title" }, h("h2", { text: "Recent runs" })), h("div", { class: "card" }, recent))));
  return () => document.removeEventListener("jobpipe:task-finished", refresh);
}

function taskCard(c, refresh) {
  const needsForm = c.params.length > 0;
  return h("div", { class: "card col" }, h("div", { class: "row" }, h("h3", { class: "grow", text: c.label }), c.danger ? h("span", { class: "badge bad", text: "deletes data" }) : null),
    h("p", { class: "muted small", style: "margin:0", text: c.help }),
    h("div", { class: "row", style: "margin-top:auto" }, h("button", { class: "btn sm " + (c.danger ? "danger" : "primary"), onclick: () => (needsForm || c.danger ? form(c, refresh) : start(c, {}, refresh)) }, icon("play", 14), needsForm || c.danger ? "Configure…" : "Run")));
}

async function start(c, params, refresh) {
  try { await runTask(c.command, params, { title: c.label }); refresh(); } catch (e) { fail(e); }
}

function form(c, refresh) {
  const values = {};
  c.params.forEach((p) => { if (p.default !== undefined) values[p.name] = p.default; });
  const err = h("div", { class: "alert bad", hidden: true });
  const controls = c.params.map((p) => {
    let input;
    if (p.type === "bool") return checkbox(p.label, !!values[p.name], (v) => { values[p.name] = v; });
    if (p.type === "search" || p.type === "source") input = selectInput([["", p.type === "search" ? "Every active role" : "All sources"], ...p.choices.map((x) => [x, x])], values[p.name] || "", (v) => { values[p.name] = v; });
    else if (p.type === "int" || p.type === "float") input = textInput(values[p.name] ?? "", { type: "number", onInput: (v) => { values[p.name] = v === "" ? undefined : Number(v); } });
    else if (p.type === "date") input = textInput(values[p.name] || "", { type: "date", onInput: (v) => { values[p.name] = v; } });
    else if (p.type === "upload") {
      input = h("input", { type: "file", accept: ".csv,text/csv" });
      input.addEventListener("change", async () => {
        const f = input.files[0]; if (!f) return;
        try { const r = await post("/api/uploads/sponsors", { filename: f.name, data: await fileToBase64(f) }); values[p.name] = r.id; toast("Uploaded " + f.name, "good"); } catch (e) { fail(e); input.value = ""; }
      });
    } else input = textInput(values[p.name] || "", { type: p.type === "url" ? "url" : "text", placeholder: p.help || "", onInput: (v) => { values[p.name] = v; } });
    return field(p.label + (p.required ? " *" : ""), input, p.help && p.type !== "token" ? p.help : undefined);
  });
  const danger = c.danger ? h("div", { class: "alert bad" }, icon("alert"), h("div", {}, h("b", { text: "This deletes data. " }), "Tick “Preview only” first where it exists, and consider copying data/jobs.sqlite as a backup.")) : null;
  overlay((close) => h("div", {}, h("h2", { text: c.label }), h("p", { class: "muted", text: c.help }), danger, h("div", { class: "col mt" }, controls), err,
    h("div", { class: "row mt-lg", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: close, text: "Cancel" }),
      h("button", { class: "btn " + (c.danger ? "danger" : "primary"), onclick: async () => {
        const params = {};
        for (const p of c.params) { const v = values[p.name]; if (v !== undefined && v !== "" && v !== false) params[p.name] = v; }
        for (const p of c.params) if (p.required && params[p.name] === undefined) { err.hidden = false; err.textContent = p.label + " is required."; return; }
        if (c.danger) {
          const wipes = params.all || (c.command === "prune" && !params.dry_run);
          if (wipes && !(await confirmDialog({ title: "Really " + c.label.toLowerCase() + "?", message: params.all ? "This removes EVERY job and match from the database." : "Matching listings will be permanently deleted.", confirmLabel: "Yes, delete", danger: true }))) return;
          params.confirm = true;
        }
        close(); start(c, params, refresh);
      }, text: "Run" }))));
}

async function viewTask(id, display) {
  try {
    const t = await get("/api/tasks/" + id + "?since=0");
    overlay((close) => h("div", {}, h("div", { class: "row" }, h("h2", { class: "grow", text: t.command }), h("span", { class: "badge " + (t.status === "done" ? "good" : t.status === "running" ? "info" : "bad"), text: t.status })),
      h("p", { class: "muted small mono", text: display }), h("div", { class: "console mt" }, t.lines.map((l) => h("div", { class: /error|traceback|failed/i.test(l) ? "err" : "", text: l || " " }))),
      h("div", { class: "row mt", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: close, text: "Close" }))), { wide: true });
  } catch (e) { fail(e); }
}
void empty; void loading; void clear;
