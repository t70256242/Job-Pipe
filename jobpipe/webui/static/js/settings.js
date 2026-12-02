import { get, put, post, h, mount, icon, confirmDialog, empty, fail, toast, pageHead, field, textInput, textArea, selectInput, chips, toggle, checkbox, tabs, loading, deepClone, download, ago } from "./core.js";
import { viewFile } from "./jobs.js";

const TABS = [["profile", "Profile"], ["pipeline", "Pipeline"], ["matching", "Matching"], ["secrets", "Secrets"], ["yaml", "config.yaml"], ["health", "Health"], ["files", "Files"]];
let cfg;

async function saveSection(name, value) {
  const r = await put("/api/config/section", { name, value });
  cfg.data[name] = value;
  toast(r.comments_preserved ? "Saved (comments kept)" : "Saved. A backup was kept.", "good");
  (r.warnings || []).slice(0, 3).forEach((w) => toast(w.message));
}
const num = (v, d) => (v === "" || v === null || v === undefined || Number.isNaN(Number(v)) ? d : Number(v));

export async function render(root, params, { go }) {
  cfg = await get("/api/config");
  let tab = TABS.some((t) => t[0] === params.tab) ? params.tab : "profile";
  const bar = h("div"), body = h("div");
  const draw = async () => {
    mount(bar, tabs(TABS, tab, (k) => { tab = k; draw(); }));
    mount(body, loading());
    try { await PANELS[tab](body, go); } catch (e) { mount(body, empty("Could not load", e.message)); }
  };
  mount(root, h("div", { class: "col" }, pageHead("Settings", "Everything lives in one file, config.yaml. These forms edit it for you."), !cfg.valid ? h("div", { class: "alert bad" }, icon("alert"), h("div", {}, h("b", { text: "config.yaml has a problem: " }), cfg.error, " Fix it in the config.yaml tab.")) : null, bar, body));
  draw();
}

const saveBtn = (fn) => h("div", { class: "row" }, h("button", { class: "btn primary", onclick: async (e) => { e.target.disabled = true; try { await fn(); } catch (err) { fail(err); } e.target.disabled = false; }, text: "Save changes" }));

const PANELS = {
  async profile(body) {
    const p = deepClone(cfg.data.profile || {});
    p.links = p.links || []; p.skills = p.skills || []; p.extra_skills = p.extra_skills || [];
    mount(body, h("div", { class: "grid g2", style: "align-items:start" },
      h("div", { class: "card col" }, h("h2", { text: "About you" }), h("p", { class: "muted small", text: "Used in cover letters and application packets." }),
        h("div", { class: "grid g2" }, field("Full name", textInput(p.name, { onInput: (v) => { p.name = v; } })), field("Email", textInput(p.email, { type: "email", onInput: (v) => { p.email = v; } }))),
        h("div", { class: "grid g2" }, field("Phone", textInput(p.phone, { onInput: (v) => { p.phone = v; } })), field("Greeting", textInput(p.hiring_team, { onInput: (v) => { p.hiring_team = v; } }), "Used as “Dear …”.")),
        field("Headline", textInput(p.headline, { placeholder: "One honest line about you", onInput: (v) => { p.headline = v; } })),
        field("Links", chips(p.links, (v) => { p.links = v; }, { placeholder: "https://… then Enter" })),
        field("Fallback hook", textArea(p.hook, { rows: 3, onInput: (v) => { p.hook = v; } }), "Opening line when no better one is found. $company and $title are filled in.")),
      h("div", { class: "card col" }, h("h2", { text: "Skills & resume" }),
        h("div", { class: "alert info" }, icon("info"), h("div", {}, "Active resume: ", h("code", { text: p.resume || "none" }), ". Change it in ", h("a", { href: "#/resume", text: "Resume studio" }), ". Skills are read from it automatically.")),
        field("Extra skills to count", chips(p.skills, (v) => { p.skills = v; }), "Only list what your resume backs up: these are written into letters as experience you have."),
        field("Extra words to recognise", chips(p.extra_skills, (v) => { p.extra_skills = v; }), "Teaches the resume reader terms it does not know."),
        saveBtn(() => saveSection("profile", p)))));
  },

  async pipeline(body) {
    const http = deepClone(cfg.data.http || {}), tracking = deepClone(cfg.data.tracking || {}), fetchc = deepClone(cfg.data.fetch || {}), scoring = deepClone(cfg.data.scoring || {});
    scoring.weights = scoring.weights || {};
    const weightKeys = Object.keys(scoring.weights);
    mount(body, h("div", { class: "col gap-lg" },
      h("div", { class: "grid g2", style: "align-items:start" },
        h("div", { class: "card col" }, h("h2", { text: "Network" }), field("User-Agent", textInput(http.user_agent, { onInput: (v) => { http.user_agent = v; } }), "Identify yourself honestly. If it still contains the example email, your profile email is used."),
          h("div", { class: "grid g3" }, field("Timeout (s)", textInput(http.timeout ?? 20, { type: "number", onInput: (v) => { http.timeout = num(v, 20); } })), field("Retries", textInput(http.retries ?? 2, { type: "number", onInput: (v) => { http.retries = num(v, 2); } })), field("Parallel workers", textInput(http.max_workers ?? 4, { type: "number", onInput: (v) => { http.max_workers = num(v, 4); } }))),
          checkbox("Fetch sources in parallel", http.parallel !== false, (v) => { http.parallel = v; }), saveBtn(() => saveSection("http", http))),
        h("div", { class: "card col" }, h("h2", { text: "Tracking" }), h("div", { class: "grid g2" }, field("Follow up after (days)", textInput(tracking.follow_up_days ?? 7, { type: "number", onInput: (v) => { tracking.follow_up_days = num(v, 7); } })), field("Keep closed jobs (days)", textInput(tracking.closed_retention_days ?? 30, { type: "number", onInput: (v) => { tracking.closed_retention_days = num(v, 30); } }))),
          h("h3", { class: "mt", text: "Safety net" }), h("div", { class: "grid g2" }, field("Close guard ratio", textInput(fetchc.close_guard_ratio ?? 0.5, { type: "number", onInput: (v) => { fetchc.close_guard_ratio = num(v, 0.5); } }), "A source that returns less than this share of its usual jobs is treated as a glitch."), field("Close guard minimum", textInput(fetchc.close_guard_min ?? 10, { type: "number", onInput: (v) => { fetchc.close_guard_min = num(v, 10); } }))),
          saveBtn(async () => { await saveSection("tracking", tracking); await saveSection("fetch", fetchc); }))),
      h("div", { class: "card col" }, h("h2", { text: "How matches are scored" }), h("p", { class: "muted small", text: "Relative weights. A weight of 0 switches that part off." }),
        h("div", { class: "grid g4" }, weightKeys.map((k) => field(k, textInput(scoring.weights[k], { type: "number", onInput: (v) => { scoring.weights[k] = num(v, 0); } })))),
        h("div", { class: "grid g2" }, field("Recency window (days)", textInput(scoring.recency_window_days ?? 42, { type: "number", onInput: (v) => { scoring.recency_window_days = num(v, 42); } }), "Older adverts score lower."), field("Similarity scale", textInput(scoring.similarity_scale ?? 6, { type: "number", onInput: (v) => { scoring.similarity_scale = num(v, 6); } }))),
        saveBtn(() => saveSection("scoring", scoring)))));
  },

  async matching(body) {
    const voc = deepClone(cfg.data.vocabulary || { replace_builtin: false, terms: [] }), mat = deepClone(cfg.data.matching || { generic_title_words: [], replace_generic_title_words: false });
    voc.terms = voc.terms || []; mat.generic_title_words = mat.generic_title_words || [];
    mount(body, h("div", { class: "grid g2", style: "align-items:start" },
      h("div", { class: "card col" }, h("h2", { text: "Your field's vocabulary" }), h("p", { class: "muted small", text: "The built-in list recognises technology skills. Hunting in another field? Switch it off and list your own terms." }),
        checkbox("Ignore the built-in tech vocabulary", !!voc.replace_builtin, (v) => { voc.replace_builtin = v; }),
        field("Terms that count as skills", chips(voc.terms, (v) => { voc.terms = v; }, { placeholder: "e.g. Triage, Safeguarding, then Enter" })), saveBtn(() => saveSection("vocabulary", voc))),
      h("div", { class: "card col" }, h("h2", { text: "Title matching" }), h("p", { class: "muted small", text: "Words that describe a level, not a field (like “senior” or “manager”) must not count as a match by themselves. Add the ones that are generic in your field." }),
        field("Extra generic words", chips(mat.generic_title_words, (v) => { mat.generic_title_words = v; }, { lower: true })),
        checkbox("Use only my list (drop the built-in words)", !!mat.replace_generic_title_words, (v) => { mat.replace_generic_title_words = v; }), saveBtn(() => saveSection("matching", mat)))));
  },

  async secrets(body) {
    const s = await get("/api/secrets");
    const values = {};
    mount(body, h("div", { class: "card col", style: "max-width:760px" }, h("h2", { text: "Secrets" }),
      h("div", { class: "alert info" }, icon("shield"), h("div", { text: "API keys are stored in the .env file next to config.yaml (owner-only permissions). They are write-only here: the panel can tell you a key is set but never shows it again." })),
      h("div", { class: "list" }, s.secrets.map((x) => { const input = h("input", { type: "password", placeholder: x.set ? "•••••••• (set)" : "not set", autocomplete: "new-password", "aria-label": x.name }); input.addEventListener("input", () => { values[x.name] = input.value; });
        return h("div", { style: "flex-wrap:wrap" }, h("div", { style: "width:210px" }, h("div", { class: "mono", text: x.name }), x.referenced ? h("div", { class: "small muted", text: "used by config.yaml" }) : null), h("span", { class: "badge " + (x.set ? "good" : ""), text: x.set ? "set" : "empty" }), h("div", { class: "grow", style: "min-width:200px" }, input),
          x.set ? h("button", { class: "btn sm ghost danger", onclick: async () => { if (!(await confirmDialog({ title: "Clear " + x.name + "?", message: "It is removed from .env.", confirmLabel: "Clear", danger: true }))) return; try { await put("/api/secrets", { values: { [x.name]: null } }); toast("Cleared", "good"); PANELS.secrets(body); } catch (e) { fail(e); } }, text: "Clear" }) : null); })),
      saveBtn(async () => { const changed = Object.fromEntries(Object.entries(values).filter(([, v]) => v)); if (!Object.keys(changed).length) return toast("Nothing to save"); await put("/api/secrets", { values: changed }); toast("Secrets saved", "good"); PANELS.secrets(body); })));
  },

  async yaml(body) {
    const raw = await get("/api/config/raw");
    const area = textArea(raw.text, { rows: 30, code: true });
    area.addEventListener("keydown", (e) => { if (e.key === "Tab") { e.preventDefault(); const s = area.selectionStart; area.setRangeText("  ", s, area.selectionEnd, "end"); } });
    const err = h("div", { class: "alert bad", hidden: true });
    mount(body, h("div", { class: "split wide-left" },
      h("div", { class: "card col" }, h("div", { class: "row" }, h("h2", { class: "grow", text: "config.yaml" }), h("button", { class: "btn sm", onclick: () => download("config.yaml", area.value, "text/yaml") }, icon("download", 14), "Download")),
        h("p", { class: "muted small", text: "The one file that controls everything. It is checked before saving, and the previous version is kept as a backup." }), area, err,
        h("div", { class: "row" }, h("button", { class: "btn primary", onclick: async (e) => { e.target.disabled = true; err.hidden = true; try { const r = await put("/api/config/raw", { text: area.value }); toast("Saved", "good"); PANELS.yaml(body); void r; } catch (x) { err.hidden = false; err.textContent = x.message; } e.target.disabled = false; }, text: "Validate & save" }),
          h("button", { class: "btn", onclick: () => PANELS.yaml(body), text: "Discard edits" }))),
      h("div", { class: "card col" }, h("h2", { text: "Backups" }), raw.backups.length ? h("div", { class: "list" }, raw.backups.slice(0, 15).map((b) => h("div", {}, h("div", { class: "grow" }, h("div", { class: "small mono", text: b.name.replace("config-", "").replace(".yaml", "") }), h("div", { class: "small muted", text: b.bytes + " bytes" })),
        h("button", { class: "btn sm", onclick: async () => { if (!(await confirmDialog({ title: "Restore this backup?", message: "The current file is backed up first.", confirmLabel: "Restore" }))) return; try { await post("/api/config/restore", { name: b.name }); toast("Restored", "good"); PANELS.yaml(body); } catch (x) { fail(x); } }, text: "Restore" })))) : h("p", { class: "muted", text: "Backups appear here after your first save." }),
        h("p", { class: "small muted", text: cfg.preserves_comments ? "Form edits keep your comments." : "Install ruamel.yaml to keep comments when forms save the file." }))));
  },

  async health(body) {
    const r = await get("/api/health");
    const tone = { ok: "good", info: "info", warn: "warn", fail: "bad" };
    const order = { fail: 0, warn: 1, info: 2, ok: 3 };
    const items = [...r.checks].sort((a, b) => (order[String(a.level).toLowerCase()] ?? 4) - (order[String(b.level).toLowerCase()] ?? 4));
    mount(body, h("div", { class: "card col", style: "max-width:900px" }, h("div", { class: "row" }, h("h2", { class: "grow", text: "Health check" }), h("button", { class: "btn sm", onclick: () => PANELS.health(body), text: "Re-check" })),
      h("div", { class: "list" }, items.map((c) => h("div", {}, h("span", { class: "badge " + (tone[String(c.level).toLowerCase()] || ""), style: "min-width:48px;justify-content:center", text: String(c.level).toLowerCase() }), h("div", { class: "grow", text: c.message }))))));
  },

  async files(body) {
    const r = await get("/api/files");
    mount(body, h("div", { class: "card", style: "max-width:900px" }, h("h2", { class: "mb", text: "Generated files" }), h("p", { class: "muted small", text: "Everything the pipeline wrote to out/: packets, shortlists, letters, fill scripts." }),
      r.files.length ? h("div", { class: "list" }, r.files.slice(0, 120).map((f) => h("div", { class: "item-click", onclick: () => viewFile(f.path) }, icon("file", 16), h("div", { class: "grow mono small trunc", text: f.path }), h("span", { class: "muted small", text: ago(new Date(f.modified * 1000).toISOString()) })))) : empty("Nothing generated yet", "Packets, letters and scripts will be listed here.")));
  },
};
void selectInput; void toggle;
