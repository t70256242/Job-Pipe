import { get, put, post, h, mount, icon, overlay, confirmDialog, empty, fail, toast, pageHead, field, textArea, selectInput, toggle, runTask, fileToBase64, deepClone, loading } from "./core.js";

let cfg;

async function saveSources(next, msg) {
  await put("/api/config/section", { name: "sources", value: next });
  cfg.data.sources = next; toast(msg || "Saved", "good");
}

export async function render(root, params, { go }) {
  cfg = await get("/api/config");
  const ov = await get("/api/overview");
  const sources = cfg.data.sources || {};
  const names = Object.keys(sources);
  const list = h("div", { class: "grid auto" });
  const draw = () => {
    mount(list);
    const current = cfg.data.sources || {};
    Object.entries(current).forEach(([name, block]) => {
      const b = block || {};
      const bits = Object.entries(b).filter(([k]) => k !== "enabled").map(([k, v]) => k + (Array.isArray(v) ? ": " + v.length + " items" : typeof v === "object" && v ? "" : ": " + String(v).slice(0, 24)));
      list.appendChild(h("div", { class: "card col" + (b.enabled ? "" : "") },
        h("div", { class: "row" }, h("h3", { class: "grow", text: name }), toggle(!!b.enabled, async (v) => { const next = deepClone(cfg.data.sources); next[name] = { ...(next[name] || {}), enabled: v }; try { await saveSources(next, name + (v ? " enabled" : " disabled")); } catch (e) { fail(e); draw(); } }, name + " enabled")),
        h("p", { class: "muted small", style: "margin:0", text: bits.length ? bits.slice(0, 4).join(" · ") : "Default settings" }),
        h("div", { class: "row", style: "margin-top:auto" }, h("button", { class: "btn sm", onclick: () => editSource(name, draw) }, icon("edit", 14), "Settings"),
          h("button", { class: "btn sm ghost danger", onclick: async () => { if (!(await confirmDialog({ title: "Remove " + name + "?", message: "Its settings are deleted from config.yaml (a backup is kept).", confirmLabel: "Remove", danger: true }))) return; const next = deepClone(cfg.data.sources); delete next[name]; try { await saveSources(next, "Removed"); draw(); } catch (e) { fail(e); } }, text: "Remove" }))));
    });
    if (!Object.keys(current).length) mount(list, empty("No sources configured", "Add one below."));
  };
  const addable = (cfg.sources_available || []).filter((s) => !names.includes(s));
  const addSel = selectInput(addable.map((s) => [s, s]), addable[0] || "");
  const csv = h("input", { type: "file", accept: ".csv,text/csv" });
  mount(root, h("div", { class: "col gap-lg" }, pageHead("Sources & data", "Where jobs come from, and the data behind the visa checks."),
    h("div", { class: "alert info" }, icon("info"), h("div", {}, h("b", { text: "Keyword sources " }), "(remotive, adzuna, jooble…) search by your role keywords. ", h("b", { text: "Board sources " }), "(greenhouse, lever, workday…) only look inside the companies you list. Keys for adzuna, jooble and usajobs go in Settings → Secrets.")),
    list,
    addable.length ? h("div", { class: "card row wrap" }, h("b", { text: "Add a source" }), h("div", { style: "min-width:200px" }, addSel), h("button", { class: "btn", onclick: async () => { const next = deepClone(cfg.data.sources || {}); next[addSel.value] = { enabled: false }; try { await saveSources(next, addSel.value + " added (switched off)"); go("sources", { t: Date.now() }); } catch (e) { fail(e); } } }, icon("plus", 15), "Add")) : null,
    h("div", { class: "grid g2" },
      h("div", { class: "card col" }, h("h2", { text: "Visa sponsor register" }), h("p", { class: "muted small", text: "Upload the government list of licensed sponsors to boost employers that can sponsor you. Currently loaded: " + ov.sponsors.toLocaleString() + " organisations." }),
        csv, h("div", { class: "row" }, h("button", { class: "btn primary", onclick: async () => {
          const f = csv.files[0]; if (!f) return toast("Choose the CSV file first", "bad");
          try { const up = await post("/api/uploads/sponsors", { filename: f.name, data: await fileToBase64(f) }); await runTask("import-sponsors", { path: up.id }, { title: "Import sponsor register" }); go("sources", { t: Date.now() }); } catch (e) { fail(e); }
        } }, icon("download", 15), "Upload and import"))),
      h("div", { class: "card col" }, h("h2", { text: "Source tools" }), h("p", { class: "muted small", text: "Test that your company board tokens still work, or find the Workday address behind a careers page." }),
        h("div", { class: "row wrap" }, h("button", { class: "btn", onclick: () => runTask("validate", {}, { title: "Validate sources" }).catch(fail), text: "Validate sources" }),
          h("button", { class: "btn", onclick: () => discover() }, "Find Workday site…"), h("a", { class: "btn ghost", href: "#/run", text: "All tasks" })))),
    h("div", { class: "card" }, h("h2", { class: "mb", text: "Database" }), h("div", { class: "row wrap" }, h("span", { class: "badge", text: ov.jobs + " jobs" }), h("span", { class: "badge", text: ov.total_matches + " matches" }), h("span", { class: "badge", text: ov.closed + " closed" }),
      Object.entries(ov.sources).map(([k, v]) => h("span", { class: "badge info", text: k + ": " + v })), h("span", { class: "right" }), h("a", { class: "btn sm", href: "#/run", text: "Prune or reset…" })))));
  draw();
}

function editSource(name, redraw) {
  const err = h("div", { class: "alert bad", hidden: true });
  const area = textArea(JSON.stringify(cfg.data.sources[name] || {}, null, 2), { rows: 16, code: true });
  overlay((close) => h("div", {}, h("h2", { text: name + " settings" }), h("p", { class: "muted small", text: "Edit as JSON. Keep \"enabled\" as true or false. Secrets belong in ${NAME} placeholders, not here." }), h("div", { class: "mt" }, area), err,
    h("div", { class: "row mt", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: close, text: "Cancel" }), h("button", { class: "btn primary", onclick: async () => {
      let block; try { block = JSON.parse(area.value); } catch (e) { err.hidden = false; err.textContent = "That is not valid JSON: " + e.message; return; }
      if (!block || typeof block !== "object" || Array.isArray(block)) { err.hidden = false; err.textContent = "Settings must be an object."; return; }
      const next = deepClone(cfg.data.sources); next[name] = block;
      try { await saveSources(next, name + " saved"); close(); redraw(); } catch (e) { err.hidden = false; err.textContent = e.message; }
    }, text: "Save" }))), { wide: true });
}

function discover() {
  const url = h("input", { type: "url", placeholder: "https://company.wd3.myworkdayjobs.com/…" });
  overlay((close) => h("div", {}, h("h2", { text: "Find a Workday site" }), h("p", { class: "muted small", text: "Paste a careers page or a single job link. The result shows the tenant and site to put in config." }), field("Address", url),
    h("div", { class: "row mt", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: close, text: "Cancel" }), h("button", { class: "btn primary", onclick: () => { const v = url.value.trim(); close(); runTask("discover", { url: v, probe: true }, { title: "Discover Workday site" }).catch(fail); }, text: "Look it up" }))));
}
void loading;
