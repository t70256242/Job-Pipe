import { get, post, h, mount, icon, overlay, statusBadge, visaBadge, scoreBox, shortDate, empty, runTask, fail, toast, pageHead, field, textInput, selectInput, textArea, checkbox, tabs, loading, clear, copyText, download, state, debounce } from "./core.js";

const STATUSES = ["new", "shortlisted", "packet_ready", "applied", "replied", "interview", "offer", "rejected", "skipped"];

export async function render(root, params, { go }) {
  const cfg = await get("/api/config");
  const roleNames = (cfg.data.searches || []).map((s) => s.name);
  const q = { search: params.search || "", status: params.status || "", min_score: params.min_score || "0", visa: "", source: "", q: "", closed: "", remote: "", sort: "score", dir: "desc", offset: 0 };
  const results = h("div");
  const info = h("div", { class: "muted small" });
  const pager = h("div", { class: "row" });

  const load = async () => {
    mount(results, loading());
    const qs = new URLSearchParams({ ...q, limit: 50 });
    try {
      const r = await get("/api/jobs?" + qs);
      info.textContent = r.total + " job" + (r.total === 1 ? "" : "s");
      if (!r.jobs.length) mount(results, empty("No jobs match", q.search || q.status || q.q ? "Loosen the filters above." : "Run fetch and rank from the Run page to fill this list."));
      else mount(results, h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, [["Score", "score"], ["Job", "company"], ["Location", ""], ["Visa", ""], ["Status", ""], ["Source", ""], ["Seen", "first_seen"]].map(([t, key]) =>
          h("th", { style: key ? "cursor:pointer" : "", onclick: key ? () => { q.dir = q.sort === key && q.dir === "desc" ? "asc" : "desc"; q.sort = key; q.offset = 0; load(); } : null }, t + (q.sort === key ? (q.dir === "desc" ? " ↓" : " ↑") : ""))))),
        h("tbody", {}, r.jobs.map((j) => h("tr", { class: "click", tabindex: "0", onclick: () => openJob(j.job_id, j.search, load), onkeydown: (e) => { if (e.key === "Enter") openJob(j.job_id, j.search, load); } },
          h("td", {}, scoreBox(j.score)),
          h("td", {}, h("div", { class: "title trunc", text: j.title }), h("div", { class: "sub", text: j.company + (j.salary ? " · " + j.salary : "") }), h("div", { class: "sub faint", text: j.search })),
          h("td", {}, h("span", { class: "trunc", style: "display:block;max-width:200px", text: j.location || "—" }), j.remote ? h("span", { class: "badge info", text: "remote" }) : null),
          h("td", {}, visaBadge(j.visa_label)), h("td", {}, statusBadge(j.status), j.closed ? h("span", { class: "badge bad", style: "margin-left:4px", text: "closed" }) : null),
          h("td", { class: "muted", text: j.source }), h("td", { class: "muted", text: shortDate(j.first_seen) })))))));
      mount(pager,
        h("button", { class: "btn sm", disabled: q.offset === 0, onclick: () => { q.offset = Math.max(0, q.offset - 50); load(); } }, "Previous"),
        h("span", { class: "muted small", text: (r.total ? q.offset + 1 : 0) + "–" + Math.min(r.total, q.offset + 50) + " of " + r.total }),
        h("button", { class: "btn sm", disabled: q.offset + 50 >= r.total, onclick: () => { q.offset += 50; load(); } }, "Next"));
    } catch (e) { mount(results, empty("Could not load jobs", e.message)); }
  };
  const reload = () => { q.offset = 0; load(); };
  const search = textInput(q.q, { type: "search", placeholder: "Search title, company, location…", onInput: debounce((v) => { q.q = v; reload(); }, 350) });
  const filters = h("div", { class: "card tight" }, h("div", { class: "grid", style: "grid-template-columns:repeat(auto-fit,minmax(150px,1fr));align-items:end" },
    field("Role", selectInput([["", "All roles"], ...roleNames.map((n) => [n, n])], q.search, (v) => { q.search = v; reload(); })),
    field("Status", selectInput([["", "Any status"], ...STATUSES.map((s) => [s, s.replace("_", " ")])], q.status, (v) => { q.status = v; reload(); })),
    field("Visa", selectInput([["", "Any"], ["sponsors", "Sponsors"], ["unknown", "Unknown"], ["mixed", "Mixed"], ["no_sponsorship", "No sponsorship"]], q.visa, (v) => { q.visa = v; reload(); })),
    field("Minimum score", textInput(q.min_score, { type: "number", onInput: debounce((v) => { q.min_score = String(Math.max(0, Math.min(100, Number(v) || 0))); reload(); }, 400) })),
    field("Search", search),
    h("div", { class: "row wrap" }, checkbox("Remote only", false, (v) => { q.remote = v ? "1" : ""; reload(); }), checkbox("Show closed", false, (v) => { q.closed = v ? "1" : ""; reload(); }))));
  mount(root, h("div", { class: "col gap-lg" },
    pageHead("Jobs", "Every match, scored against your resume.", info),
    filters, results, h("div", { class: "row", style: "justify-content:flex-end" }, pager)));
  load();
  if (params.job) openJob(Number(params.job), params.search, load);
}

// ----------------------------------------------------------------- detail drawer
export async function openJob(jobId, search, onChange) {
  let job;
  try { job = await get("/api/jobs/" + jobId + (search ? "?search=" + encodeURIComponent(search) : "")); } catch (e) { return fail(e); }
  const match = job.matches.find((m) => m.search === search) || job.matches[0];
  const activeSearch = match ? match.search : search || "";
  let tab = "overview";
  const body = h("div");
  const notes = textArea(match ? match.notes : "", { rows: 3, placeholder: "Notes about this job, contacts, interview dates…" });
  const deadline = textInput(job.deadline, { type: "date" });
  const statusSel = selectInput(STATUSES.map((s) => [s, s.replace("_", " ")]), match ? match.status : "new");

  const saveStatus = async (status, extra = {}) => {
    try {
      await post("/api/jobs/" + jobId + "/status", { status, search: activeSearch, notes: notes.value, deadline: deadline.value || undefined, ...extra });
      toast("Saved: " + status.replace("_", " "), "good");
      statusSel.value = status;
      if (onChange) onChange();
    } catch (e) { fail(e); }
  };

  const draw = () => {
    if (tab === "overview") {
      mount(body,
        match ? h("div", { class: "card flat" }, h("h4", { class: "mb", text: "Why it scored " + Math.round(match.score) }), match.reasons.length ? h("ul", { style: "margin:0;padding-left:18px" }, match.reasons.map((r) => h("li", { text: String(r) }))) : h("span", { class: "muted", text: "No reasons recorded." })) : empty("Not matched", "This job has no match row for the selected role."),
        job.hook ? h("div", { class: "card flat mt" }, h("h4", { class: "mb", text: "Cover-letter hook" }), h("p", { text: job.hook }), h("button", { class: "btn sm", onclick: () => copyText(job.hook) }, icon("copy", 14), "Copy")) : null,
        h("div", { class: "card flat mt" }, h("h4", { class: "mb" }, "Visa evidence ", visaBadge(job.visa_label)),
          job.visa_hits.length ? h("div", { class: "col" }, job.visa_hits.map((hit) => {
            const obj = hit && typeof hit === "object" ? hit : {};
            const text = typeof hit === "string" ? hit : String(obj.evidence || obj.match || "");
            const pol = String(obj.polarity || "note");
            return h("div", { class: "small" }, h("span", { class: "badge " + (pol === "negative" ? "bad" : pol === "positive" ? "good" : ""), text: pol }), " ", h("span", { class: "muted", text: "…" + text + "…" }));
          })) : h("span", { class: "muted", text: "No sponsorship wording found in the advert." })),
        h("div", { class: "card flat mt" }, h("h4", { class: "mb", text: "Tracking" }), h("div", { class: "col" },
          h("div", { class: "row wrap" }, ["shortlisted", "applied", "interview", "offer", "rejected", "skipped"].map((s) => h("button", { class: "btn sm " + (match && match.status === s ? "primary" : ""), onclick: () => saveStatus(s), text: s.replace("_", " ") }))),
          h("div", { class: "grid g2" }, field("Status", statusSel), field("Closing date", deadline)),
          field("Notes", notes),
          h("div", { class: "row" }, h("button", { class: "btn primary", onclick: () => saveStatus(statusSel.value), text: "Save changes" }),
            h("button", { class: "btn", onclick: async () => { try { await post("/api/jobs/" + jobId + "/snooze", { days: 7, search: activeSearch }); toast("Follow-up pushed 7 days", "good"); if (onChange) onChange(); } catch (e) { fail(e); } }, text: "Snooze follow-up 7d" }))),
          match && match.follow_up_at ? h("p", { class: "small muted mt", text: "Follow-up due " + shortDate(match.follow_up_at) }) : null));
    } else if (tab === "description") {
      mount(body, job.description ? h("div", { class: "pre", text: job.description }) : empty("No description stored", "Use “Fetch missing descriptions” on the Run page."));
    } else if (tab === "documents") {
      mount(body,
        h("div", { class: "card flat" }, h("h4", { class: "mb", text: "Create documents for this job" }), h("div", { class: "row wrap" },
          h("button", { class: "btn", onclick: () => window.jobpipeGo("letter", { job: jobId, search: activeSearch }), text: "Write cover letter" }),
          h("button", { class: "btn", onclick: () => window.jobpipeGo("resume", { tab: "builder", job: jobId, search: activeSearch }), text: "Tailor resume" }),
          h("button", { class: "btn", onclick: () => runTask("brief", { job_id: jobId, search: activeSearch || undefined }, { title: "CV brief" }).catch(fail), text: "CV brief" }),
          h("button", { class: "btn", onclick: () => runTask("assist", { job_id: jobId, search: activeSearch || undefined }, { title: "Fill script" }).then(draw).catch(fail), text: "Browser fill script" }))),
        h("h4", { class: "mt-lg mb", text: "Saved packet files" }),
        job.packet_files.length ? h("div", { class: "list" }, job.packet_files.map((f) => h("div", { class: "item-click", onclick: () => viewFile(f.path) }, icon("file", 16), h("div", { class: "grow", text: f.name }), h("span", { class: "muted small", text: f.bytes + " B" })))) : h("p", { class: "muted", text: "No packet yet. Packets are written by the “Application packets” task." }));
    }
  };
  const tabBar = h("div");
  const drawTabs = () => mount(tabBar, tabs([["overview", "Overview"], ["description", "Description"], ["documents", "Documents"]], tab, (k) => { tab = k; drawTabs(); draw(); }));
  overlay((close) => h("div", { style: "display:contents" },
    h("div", { class: "drawer-head" }, match ? scoreBox(match.score) : null, h("div", { class: "grow" }, h("h2", { text: job.title }), h("div", { class: "muted", text: job.company + (job.location ? " · " + job.location : "") + (job.salary ? " · " + job.salary : "") }),
      h("div", { class: "row wrap mt" }, visaBadge(job.visa_label), match ? statusBadge(match.status) : null, h("span", { class: "badge", text: job.source }), job.closed ? h("span", { class: "badge bad", text: "closed" }) : null, activeSearch ? h("span", { class: "badge accent", text: activeSearch }) : null)),
      job.url ? h("a", { class: "btn sm", href: job.url }, icon("ext", 14), "Open posting") : null, h("button", { class: "btn sm ghost icon", "aria-label": "Close", onclick: close }, icon("x", 16))),
    h("div", { class: "drawer-body" }, tabBar, body)), { drawer: true });
  drawTabs(); draw();
}

export async function viewFile(path) {
  try {
    const f = await get("/api/files/content?path=" + encodeURIComponent(path));
    overlay((close) => h("div", {}, h("div", { class: "row" }, h("h2", { class: "grow", text: f.name }), h("button", { class: "btn sm", onclick: () => copyText(f.text) }, icon("copy", 14), "Copy"), h("button", { class: "btn sm", onclick: () => download(f.name, f.text) }, icon("download", 14), "Download")),
      h("div", { class: "pre mt", text: f.text }), h("div", { class: "row mt", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: close, text: "Close" }))), { wide: true });
  } catch (e) { fail(e); }
}
void state; void clear;
