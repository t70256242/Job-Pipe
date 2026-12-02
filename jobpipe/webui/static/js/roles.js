import { get, put, h, mount, icon, overlay, confirmDialog, empty, fail, toast, pageHead, field, textInput, selectInput, chips, toggle, checkbox, deepClone } from "./core.js";

const TEMPLATES = [
  ["Software engineer", { keywords: ["software engineer", "backend developer", "full stack developer", "python developer"], seniority_exclude: ["intern", "placement"], visa: { needs_sponsorship: false } }],
  ["Data & analytics", { keywords: ["data engineer", "data analyst", "analytics engineer", "data scientist"], visa: { needs_sponsorship: false } }],
  ["Nursing & healthcare", { keywords: ["registered nurse", "staff nurse", "healthcare assistant", "clinical support worker"], title_filter: "token", visa: { needs_sponsorship: true, allow_unknown: true, drop_explicit_refusals: true, boost: 1.5 } }],
  ["Marketing", { keywords: ["marketing manager", "digital marketing", "content marketing", "seo specialist"], visa: { needs_sponsorship: false } }],
  ["Finance & accounting", { keywords: ["accountant", "financial analyst", "management accountant", "audit associate"], visa: { needs_sponsorship: false } }],
  ["Teaching", { keywords: ["secondary teacher", "teaching assistant", "maths teacher", "science teacher"], title_filter: "token", visa: { needs_sponsorship: true, allow_unknown: true, drop_explicit_refusals: true } }],
  ["Any remote role", { keywords: ["your job title here"], remote: "only", locations: [], location_exclude: [], visa: { needs_sponsorship: false } }],
  ["Blank", { keywords: [] }],
];
const LIST_KEYS = ["keywords", "locations", "location_priority", "location_exclude", "seniority_include", "seniority_exclude", "exclude_companies", "exclude_title_keywords", "extra_exclusions"];

let doc = null; // { searches, defaults, sources:{name:{enabled}} }

async function loadDoc() {
  const c = await get("/api/config");
  doc = { searches: c.data.searches || [], defaults: c.data.defaults || {}, sources: c.data.sources || {}, available: c.sources_available };
  return doc;
}
async function save(searches, message) {
  const r = await put("/api/config/section", { name: "searches", value: searches });
  doc.searches = searches;
  toast(message || "Saved", "good");
  (r.warnings || []).slice(0, 2).forEach((w) => toast(w.message, ""));
}
const effective = (role) => ({ ...deepClone(doc.defaults), ...deepClone(role) });

export async function render(root, params, { go }) {
  await loadDoc();
  const grid = h("div", { class: "grid auto" });
  const draw = () => {
    mount(grid);
    if (!doc.searches.length) { mount(grid, empty("No roles yet", "A role is one kind of job you are hunting for. Add your first.")); return; }
    doc.searches.forEach((role, i) => {
      const e = effective(role);
      const on = role.enabled !== false;
      grid.appendChild(h("div", { class: "card role-card" + (on ? "" : " off") },
        h("div", { class: "row" }, h("h3", { class: "grow", text: role.name || "(unnamed)" }), toggle(on, async (v) => {
          const next = deepClone(doc.searches); next[i].enabled = v;
          try { await save(next, v ? "Role switched on" : "Role parked"); draw(); } catch (err) { fail(err); draw(); }
        }, "Enabled")),
        h("div", { class: "row wrap", style: "gap:6px" }, (e.keywords || []).slice(0, 8).map((k) => h("span", { class: "chip plain", text: k })), (e.keywords || []).length > 8 ? h("span", { class: "muted small", text: "+" + (e.keywords.length - 8) }) : null,
          !(e.keywords || []).length ? h("span", { class: "muted small", text: "No keywords yet" }) : null),
        h("div", { class: "row wrap" },
          h("span", { class: "badge " + (e.visa && e.visa.needs_sponsorship === false ? "" : "accent"), text: e.visa && e.visa.needs_sponsorship === false ? "no sponsorship needed" : "needs sponsorship" }),
          h("span", { class: "badge info", text: "remote: " + (e.remote || "any") }),
          e.salary_min ? h("span", { class: "badge", text: "≥ " + Number(e.salary_min).toLocaleString() }) : null,
          h("span", { class: "badge", text: (e.locations || []).length + " locations" })),
        h("div", { class: "row", style: "margin-top:auto" },
          h("button", { class: "btn sm", onclick: () => edit(i) }, icon("edit", 14), "Edit"),
          h("button", { class: "btn sm ghost", onclick: () => go("jobs", { search: role.name }), text: "View jobs" }),
          h("span", { class: "right" }),
          h("button", { class: "btn sm ghost icon", "aria-label": "Duplicate", title: "Duplicate", onclick: async () => {
            const copy = deepClone(role); copy.name = uniqueName(role.name + "-copy");
            try { await save([...doc.searches, copy], "Duplicated"); draw(); } catch (err) { fail(err); }
          } }, icon("copy2", 15)),
          h("button", { class: "btn sm ghost icon", "aria-label": "Delete", title: "Delete", onclick: async () => {
            if (!(await confirmDialog({ title: "Delete “" + role.name + "”?", message: "The role is removed from config.yaml (a backup is kept). Jobs already matched stay in the database.", confirmLabel: "Delete", danger: true }))) return;
            try { await save(doc.searches.filter((_, k) => k !== i), "Deleted"); draw(); } catch (err) { fail(err); }
          } }, icon("trash", 15)))));
    });
  };
  const menu = () => overlay((close) => h("div", {}, h("h2", { text: "New role" }), h("p", { class: "muted", text: "Start from a template for your field. You can change everything afterwards." }),
    h("div", { class: "grid g2 mt" }, TEMPLATES.map(([label, base]) => h("button", { class: "btn", style: "height:auto;padding:12px;justify-content:flex-start", onclick: () => { close(); const r = deepClone(base); r.name = uniqueName(label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "role"); edit(-1, r); } }, h("div", { style: "text-align:left" }, h("b", { text: label }), h("div", { class: "muted small", style: "font-weight:400", text: (base.keywords || []).slice(0, 3).join(", ") || "Start empty" })))))));
  mount(root, h("div", { class: "col gap-lg" },
    pageHead("Roles", "Each role is a different kind of job to hunt for. All are scored against your active resume.", h("button", { class: "btn primary", onclick: menu }, icon("plus"), "New role")),
    doc.searches.some((r) => r.enabled !== false) ? null : h("div", { class: "alert warn" }, icon("alert"), h("div", { text: "Every role is parked, so fetch and rank have nothing to do. Switch one on." })), grid));
  draw();
}

function uniqueName(base) {
  const names = new Set(doc.searches.map((s) => s.name));
  let n = base, i = 2;
  while (names.has(n)) n = base + "-" + i++;
  return n;
}

function edit(index, fresh) {
  const original = index >= 0 ? doc.searches[index] : {};
  const role = deepClone(index >= 0 ? original : fresh);
  const eff = { ...effective(role) };
  const m = {
    name: role.name || "", enabled: role.enabled !== false,
    remote: eff.remote || "any", title_filter: eff.title_filter || "domain",
    salary_min: eff.salary_min || "", min_score: eff.min_score ?? 0, max_results: eff.max_results ?? 200,
    visa: { needs_sponsorship: true, allow_unknown: true, drop_explicit_refusals: true, boost: 1, ...(eff.visa || {}) },
    sources: Array.isArray(role.sources) ? role.sources : null,
  };
  for (const k of LIST_KEYS) m[k] = [...(eff[k] || [])];
  const err = h("div", { class: "alert bad", hidden: true });

  const form = h("div", { class: "col gap-lg" },
    h("div", { class: "card flat col" }, h("h3", { text: "The role" }),
      field("Name", textInput(m.name, { placeholder: "e.g. backend-london", onInput: (v) => { m.name = v; } }), "Used in reports and file names. Letters, digits, dashes."),
      field("Job titles to look for", chips(m.keywords, (v) => { m.keywords = v; }, { placeholder: "e.g. registered nurse, then Enter" }), "Phrases that appear in the job title."),
      checkbox("This role is switched on", m.enabled, (v) => { m.enabled = v; })),
    h("div", { class: "card flat col" }, h("h3", { text: "Where" }),
      field("Accept these places", chips(m.locations, (v) => { m.locations = v; }), "Empty = anywhere. Include “Remote” if you want remote jobs."),
      field("Rank these first", chips(m.location_priority, (v) => { m.location_priority = v; })),
      field("Reject these places", chips(m.location_exclude, (v) => { m.location_exclude = v; }, { lower: true }), "Single words match whole words; phrases match as text."),
      field("Remote work", selectInput([["any", "Any"], ["only", "Remote only"], ["exclude", "On-site only"]], m.remote, (v) => { m.remote = v; }))),
    h("div", { class: "card flat col" }, h("h3", { text: "Level and pay" }),
      field("Only these seniority words", chips(m.seniority_include, (v) => { m.seniority_include = v; }), "e.g. senior, lead. Empty = any."),
      field("Never these seniority words", chips(m.seniority_exclude, (v) => { m.seniority_exclude = v; }), "e.g. intern, graduate."),
      h("div", { class: "grid g3" },
        field("Minimum salary (per year)", textInput(m.salary_min, { type: "number", onInput: (v) => { m.salary_min = v; } }), "Unknown salaries are kept."),
        field("Minimum score", textInput(m.min_score, { type: "number", onInput: (v) => { m.min_score = v; } })),
        field("Max results", textInput(m.max_results, { type: "number", onInput: (v) => { m.max_results = v; } })))),
    h("div", { class: "card flat col" }, h("h3", { text: "Filtering" }),
      field("Title matching", selectInput([["domain", "Domain: must share a field word (recommended)"], ["token", "Token: any keyword word"], ["off", "Off: no title filter"]], m.title_filter, (v) => { m.title_filter = v; })),
      field("Skip these companies", chips(m.exclude_companies, (v) => { m.exclude_companies = v; }, { lower: true })),
      field("Skip titles containing", chips(m.exclude_title_keywords, (v) => { m.exclude_title_keywords = v; }, { lower: true })),
      field("Skip adverts mentioning", chips(m.extra_exclusions, (v) => { m.extra_exclusions = v; }), "Phrases in the description, e.g. “security clearance”.")),
    h("div", { class: "card flat col" }, h("h3", { text: "Visa" }),
      checkbox("I need visa sponsorship", m.visa.needs_sponsorship, (v) => { m.visa.needs_sponsorship = v; }),
      checkbox("Keep adverts that do not mention sponsorship", m.visa.allow_unknown, (v) => { m.visa.allow_unknown = v; }),
      checkbox("Drop adverts that say they do not sponsor", m.visa.drop_explicit_refusals, (v) => { m.visa.drop_explicit_refusals = v; }),
      field("Visa weight in scoring", textInput(m.visa.boost, { type: "number", onInput: (v) => { m.visa.boost = v; } }), "1 = normal, 1.5 = matters more.")),
    h("div", { class: "card flat col" }, h("h3", { text: "Sources for this role" }), sourcePicker(m)));

  overlay((close) => h("div", { style: "display:contents" },
    h("div", { class: "drawer-head" }, h("div", { class: "grow" }, h("h2", { text: index >= 0 ? "Edit role" : "New role" }), h("div", { class: "muted small", text: "Changes are written to config.yaml with a backup." })), h("button", { class: "btn sm ghost icon", "aria-label": "Close", onclick: close }, icon("x", 16))),
    h("div", { class: "drawer-body" }, err, form),
    h("div", { class: "drawer-foot" }, h("button", { class: "btn", onclick: close, text: "Cancel" }), h("button", { class: "btn primary", onclick: async (ev) => {
      const out = build(role, m, index);
      if (typeof out === "string") { err.hidden = false; err.textContent = out; err.scrollIntoView({ block: "nearest" }); return; }
      ev.target.disabled = true;
      const next = deepClone(doc.searches);
      if (index >= 0) next[index] = out; else next.push(out);
      try { await save(next, "Role saved"); close(); window.dispatchEvent(new HashChangeEvent("hashchange")); } catch (e) { err.hidden = false; err.textContent = e.message; ev.target.disabled = false; }
    }, text: "Save role" }))), { drawer: true });
}

function sourcePicker(m) {
  const enabled = Object.entries(doc.sources).filter(([, v]) => v && v.enabled).map(([k]) => k);
  const wrap = h("div", { class: "col" });
  const draw = () => {
    mount(wrap,
      h("div", { class: "seg" }, h("button", { "aria-pressed": String(m.sources === null), onclick: () => { m.sources = null; draw(); }, text: "All enabled sources" }), h("button", { "aria-pressed": String(m.sources !== null), onclick: () => { m.sources = m.sources || [...enabled]; draw(); }, text: "Only some" })),
      m.sources !== null ? h("div", { class: "row wrap" }, (enabled.length ? enabled : doc.available).map((s) => checkbox(s, m.sources.includes(s), (v) => { m.sources = v ? [...m.sources, s] : m.sources.filter((x) => x !== s); }))) : h("span", { class: "muted small", text: enabled.length ? "Uses: " + enabled.join(", ") : "No sources are enabled yet (see Sources & data)." }));
  };
  draw();
  return wrap;
}

// Turn the form model into the YAML entry, writing only what matters.
function build(original, m, index) {
  const name = m.name.trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9 _.-]{0,59}$/.test(name)) return "Give the role a name (letters, digits, spaces, dashes; up to 60 characters).";
  if (doc.searches.some((s, i) => s.name === name && i !== index)) return "Another role already uses that name.";
  if (!m.keywords.length) return "Add at least one job title to look for.";
  const salary = m.salary_min === "" ? null : Number(m.salary_min);
  if (salary !== null && (!Number.isFinite(salary) || salary < 0)) return "Minimum salary must be a positive number.";
  const minScore = Number(m.min_score), maxRes = Number(m.max_results), boost = Number(m.visa.boost);
  if (!Number.isFinite(minScore) || minScore < 0 || minScore > 100) return "Minimum score must be between 0 and 100.";
  if (!Number.isInteger(maxRes) || maxRes < 1 || maxRes > 5000) return "Max results must be a whole number from 1 to 5000.";
  if (!Number.isFinite(boost) || boost <= 0 || boost > 10) return "Visa weight must be between 0 and 10.";

  const out = deepClone(original);
  const defaults = doc.defaults;
  const put1 = (key, value) => {
    const same = JSON.stringify(value) === JSON.stringify(defaults[key]);
    if (same && !(key in original)) delete out[key]; else out[key] = value;
  };
  out.name = name;
  if (m.enabled) { if ("enabled" in out) out.enabled = true; } else out.enabled = false;
  for (const k of LIST_KEYS) put1(k, m[k]);
  put1("remote", m.remote); put1("title_filter", m.title_filter);
  if (salary === null) delete out.salary_min; else out.salary_min = salary;
  put1("min_score", minScore); put1("max_results", maxRes);
  out.visa = { ...(original.visa || {}), needs_sponsorship: !!m.visa.needs_sponsorship, allow_unknown: !!m.visa.allow_unknown, drop_explicit_refusals: !!m.visa.drop_explicit_refusals, boost };
  if (m.sources === null) delete out.sources; else out.sources = m.sources;
  // Name first so the file reads naturally.
  const { name: n, ...rest } = out;
  return { name: n, ...rest };
}
