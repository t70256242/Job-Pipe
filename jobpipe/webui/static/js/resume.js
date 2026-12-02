import { get, post, put, h, mount, icon, overlay, confirmDialog, empty, fail, toast, pageHead, field, textInput, textArea, selectInput, chips, checkbox, tabs, fileToBase64, download, copyText, debounce, deepClone, spinner, loading, clear } from "./core.js";

export async function render(root, params, { go }) {
  let tab = params.tab === "builder" ? "builder" : "active";
  const info = await get("/api/resume");
  const body = h("div");
  const bar = h("div");
  const draw = () => {
    mount(bar, tabs([["active", "Active resume"], ["builder", "Resume builder"]], tab, (k) => { tab = k; draw(); }));
    if (tab === "active") activeTab(body, info, () => go("resume", { t: Date.now() })); else builderTab(body, info, params);
  };
  mount(root, h("div", { class: "col" }, pageHead("Resume studio", "The resume below is what every role is scored against. Build or upload it here."), bar, body));
  draw();
}

// ------------------------------------------------------------------ active
function activeTab(body, info, refresh) {
  const r = info.resume;
  const file = h("input", { type: "file", accept: ".md,.txt,.pdf,.docx" });
  const setActive = { v: true };
  const upload = async () => {
    const f = file.files[0]; if (!f) return toast("Choose a file first", "bad");
    try {
      const res = await post("/api/resume/upload", { filename: f.name, data: await fileToBase64(f), set_active: setActive.v });
      toast(res.warning ? "Saved, but: " + res.warning : "Uploaded " + f.name, res.warning ? "" : "good"); refresh();
    } catch (e) { fail(e); }
  };
  const pick = selectInput(info.files.map((f) => [f, f]), (r.path || "").split("/").pop(), () => {});
  mount(body, h("div", { class: "col gap-lg" },
    h("div", { class: "grid g2" },
      h("div", { class: "card col" }, h("div", { class: "row" }, h("h2", { class: "grow", text: "Current resume" }), r.path ? h("span", { class: "badge " + (r.exists && !r.problem ? "good" : "bad"), text: r.exists && !r.problem ? "readable" : "problem" }) : h("span", { class: "badge warn", text: "none set" })),
        r.path ? h("p", { class: "mono small", text: r.path + (r.chars ? "  ·  " + r.chars.toLocaleString() + " characters" : "") }) : h("p", { class: "muted", text: "No resume is set. Upload one or build one." }),
        r.problem ? h("div", { class: "alert bad" }, icon("alert"), h("div", { text: r.problem })) : null,
        r.unbacked && r.unbacked.length ? h("div", { class: "alert warn" }, icon("alert"), h("div", {}, h("b", { text: "Skills in settings that your resume never mentions: " }), r.unbacked.join(", "), ". Cover letters would claim them. Add them to your resume if true, or remove them in Settings → Profile.")) : null,
        h("h4", { text: "Skills detected" }), r.skills.length ? h("div", { class: "row wrap", style: "gap:6px" }, r.skills.map((s) => h("span", { class: "chip plain", text: s }))) : h("span", { class: "muted small", text: "None detected. For a non-tech field, add your own vocabulary in Settings → Matching." })),
      h("div", { class: "card col" }, h("h2", { text: "Use a different resume" }),
        h("p", { class: "muted small", text: "Accepted: .md, .txt, .pdf (needs pypdf), .docx (needs python-docx). Files are stored in profiles/, which is git-ignored." }),
        file, checkbox("Make it my active resume", true, (v) => { setActive.v = v; }), h("div", {}, h("button", { class: "btn primary", onclick: upload }, icon("download", 15), "Upload")),
        info.files.length ? h("div", { class: "col" }, h("hr"), h("label", { class: "f" }, "Or switch to a file already in profiles/", pick), h("div", {}, h("button", { class: "btn", onclick: async () => { try { await post("/api/resume/active", { name: pick.value }); toast("Active resume changed", "good"); refresh(); } catch (e) { fail(e); } }, text: "Use this file" }))) : null)),
    info.preview ? h("div", { class: "card" }, h("h2", { class: "mb", text: "What the scorer reads" }), h("div", { class: "pre", text: info.preview })) : null));
}

// ------------------------------------------------------------------ builder
const blank = () => ({ basics: { name: "", headline: "", email: "", phone: "", location: "", links: [] }, summary: "", skills: [], experience: [], education: [], projects: [], certifications: [] });

async function builderTab(body, info, params) {
  mount(body, loading());
  const cfg = (await get("/api/config")).data;
  let data = info.builder ? deepClone(info.builder) : blank();
  if (!info.builder) {
    const p = cfg.profile || {};
    if (p.name && p.name !== "Your Name") data.basics.name = p.name;
    if (p.email && p.email !== "you@example.com") data.basics.email = p.email;
    if (p.phone) data.basics.phone = p.phone;
    data.basics.headline = p.headline || "";
    data.basics.links = (p.links || []).map((u) => ({ label: "", url: u }));
  }
  let template = "classic";
  let tailorJob = params.job ? Number(params.job) : null;
  let tailorText = "";
  const frame = h("iframe", { class: "preview", sandbox: "allow-same-origin", title: "Resume preview" });
  const status = h("span", { class: "muted small" });
  const problems = h("div");
  const report = h("div");
  const form = h("div", { class: "col" });
  let seq = 0;

  const renderPreview = async () => {
    const mine = ++seq;
    mount(status, spinner(), " updating");
    try {
      const payload = { data, template, format: "html" };
      if (tailorJob) payload.job_id = tailorJob; else if (tailorText.trim()) payload.job_text = tailorText;
      const r = await post("/api/resume/builder/render", payload);
      if (mine !== seq) return;
      frame.src = r.preview_url; status.textContent = "";
      mount(problems, r.problems.length ? h("div", { class: "alert warn" }, icon("alert"), h("div", {}, h("b", { text: "To improve: " }), h("ul", { style: "margin:4px 0 0;padding-left:18px" }, r.problems.slice(0, 6).map((p) => h("li", { text: p }))))) : h("div", { class: "alert good" }, icon("check"), h("div", { text: "Looks complete." })));
      mount(report, r.report ? h("div", { class: "card flat col" }, h("div", { class: "row" }, h("h4", { class: "grow", text: "Tailored for this advert" }), h("span", { class: "badge " + (r.report.coverage >= 60 ? "good" : "warn"), text: r.report.coverage + "% of advert terms covered" })),
        r.report.matched_skills.length ? h("div", {}, h("div", { class: "small muted", text: "Your skills they ask for (moved first):" }), h("div", { class: "row wrap", style: "gap:6px" }, r.report.matched_skills.map((s) => h("span", { class: "chip", text: s })))) : null,
        r.report.missing_terms.length ? h("div", {}, h("div", { class: "small muted", text: "Terms in the advert your resume never mentions. Add them only if they are true:" }), h("div", { class: "row wrap", style: "gap:6px" }, r.report.missing_terms.map((s) => h("span", { class: "chip plain", text: s })))) : null,
        h("div", { class: "small muted", text: "Tailoring only re-orders what you wrote. It does not change the saved resume." })) : null);
    } catch (e) { if (mine === seq) { status.textContent = ""; fail(e); } }
  };
  const changed = debounce(renderPreview, 550);

  // ---- form builders
  const sect = (title, ...kids) => h("div", { class: "card flat col" }, h("h3", { text: title }), ...kids);
  const bind = (obj, key, opts = {}) => textInput(obj[key], { ...opts, onInput: (v) => { obj[key] = v; changed(); } });
  const listEditor = (arr, makeBlank, renderItem, addLabel) => {
    const box = h("div", { class: "col" });
    const draw = () => {
      mount(box, arr.map((item, i) => h("div", { class: "entry-card col" }, renderItem(item, i),
        h("div", { class: "row" }, h("button", { class: "btn sm ghost", disabled: i === 0, onclick: () => { [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]]; draw(); changed(); }, text: "↑ Up" }),
          h("button", { class: "btn sm ghost", disabled: i === arr.length - 1, onclick: () => { [arr[i + 1], arr[i]] = [arr[i], arr[i + 1]]; draw(); changed(); }, text: "↓ Down" }), h("span", { class: "right" }),
          h("button", { class: "btn sm ghost danger", onclick: () => { arr.splice(i, 1); draw(); changed(); } }, icon("trash", 14), "Remove")))),
        h("div", {}, h("button", { class: "btn sm", onclick: () => { arr.push(makeBlank()); draw(); changed(); } }, icon("plus", 14), addLabel)));
    };
    draw(); return box;
  };
  const lines = (obj, key) => textArea((obj[key] || []).join("\n"), { rows: 4, placeholder: "One achievement per line. Start with a verb and include a number.", onInput: (v) => { obj[key] = v.split("\n").map((s) => s.trim()).filter(Boolean); changed(); } });
  const dates = (e) => h("div", { class: "grid g2" }, field("Start", bind(e, "start", { placeholder: "2021-03" })), field("End", bind(e, "end", { placeholder: "Present" })));

  const buildForm = () => {
    mount(form,
      sect("About you", h("div", { class: "grid g2" }, field("Full name", bind(data.basics, "name")), field("Headline", bind(data.basics, "headline", { placeholder: "e.g. Registered nurse, 6 years in A&E" }))),
        h("div", { class: "grid g3" }, field("Email", bind(data.basics, "email", { type: "email" })), field("Phone", bind(data.basics, "phone")), field("Location", bind(data.basics, "location"))),
        h("h4", { text: "Links" }), listEditor(data.basics.links, () => ({ label: "", url: "" }), (l) => h("div", { class: "grid g2" }, field("Label", bind(l, "label", { placeholder: "GitHub" })), field("URL", bind(l, "url", { type: "url", placeholder: "https://…" }))), "Add link")),
      sect("Summary", textArea(data.summary, { rows: 4, placeholder: "Two or three lines: who you are, what you do best, what you want next.", onInput: (v) => { data.summary = v; changed(); } })),
      sect("Skills", listEditor(data.skills, () => ({ group: "", items: [] }), (g) => h("div", { class: "col" }, field("Group", bind(g, "group", { placeholder: "e.g. Languages, Clinical, Tools" })), field("Skills", chips(g.items, (v) => { g.items = v; changed(); }))), "Add skill group")),
      sect("Experience", listEditor(data.experience, () => ({ title: "", company: "", location: "", start: "", end: "", bullets: [] }), (e) => h("div", { class: "col" },
        h("div", { class: "grid g2" }, field("Job title", bind(e, "title")), field("Employer", bind(e, "company"))), h("div", { class: "grid g2" }, field("Location", bind(e, "location")), dates(e)), field("Achievements", lines(e, "bullets"))), "Add job")),
      sect("Education", listEditor(data.education, () => ({ degree: "", school: "", location: "", start: "", end: "", details: [] }), (e) => h("div", { class: "col" },
        h("div", { class: "grid g2" }, field("Qualification", bind(e, "degree")), field("School", bind(e, "school"))), h("div", { class: "grid g2" }, field("Location", bind(e, "location")), dates(e)), field("Details (optional)", lines(e, "details"))), "Add education")),
      sect("Projects (optional)", listEditor(data.projects, () => ({ name: "", url: "", description: "", bullets: [] }), (p) => h("div", { class: "col" },
        h("div", { class: "grid g2" }, field("Name", bind(p, "name")), field("URL", bind(p, "url", { type: "url" }))), field("One-line description", bind(p, "description")), field("Highlights", lines(p, "bullets"))), "Add project")),
      sect("Certifications (optional)", listEditor(data.certifications, () => ({ name: "", issuer: "", date: "" }), (c) => h("div", { class: "grid g3" }, field("Name", bind(c, "name")), field("Issuer", bind(c, "issuer")), field("Date", bind(c, "date"))), "Add certification")));
  };
  buildForm();

  // ---- toolbar
  const exportAs = async (fmt, ext, mime) => { try { const r = await post("/api/resume/builder/render", { data, template, format: fmt, ...(tailorJob ? { job_id: tailorJob } : tailorText.trim() ? { job_text: tailorText } : {}) }); download("resume." + ext, r.content, mime); } catch (e) { fail(e); } };
  const jobSel = h("select", { "aria-label": "Tailor for a job" }, h("option", { value: "" }, "Not tailored"));
  get("/api/jobs?limit=60").then((r) => { r.jobs.forEach((j) => jobSel.appendChild(h("option", { value: j.job_id, selected: tailorJob === j.job_id }, j.title + " — " + j.company))); if (tailorJob && !r.jobs.some((j) => j.job_id === tailorJob)) jobSel.appendChild(h("option", { value: tailorJob, selected: true }, "Job #" + tailorJob)); }).catch(() => {});
  jobSel.addEventListener("change", () => { tailorJob = jobSel.value ? Number(jobSel.value) : null; renderPreview(); });
  const paste = textArea("", { rows: 3, placeholder: "…or paste any job advert here", onInput: debounce((v) => { tailorText = v; if (!tailorJob) renderPreview(); }, 700) });

  const tpl = selectInput([["classic", "Classic"], ["modern", "Modern"], ["compact", "Compact"]], template, (v) => { template = v; renderPreview(); });
  const toolbar = h("div", { class: "card tight col" },
    h("div", { class: "row wrap" }, tpl,
      h("button", { class: "btn sm", onclick: async () => { try { const r = await put("/api/resume/builder", { data }); data = r.data; toast("Draft saved to profiles/resume_data.json", "good"); } catch (e) { fail(e); } }, text: "Save draft" }),
      h("button", { class: "btn sm primary", onclick: async () => {
        if (!(await confirmDialog({ title: "Use this as your active resume?", message: "It is saved as profiles/resume_built.md and becomes the resume every role is scored against.", confirmLabel: "Use it" }))) return;
        try { await post("/api/resume/builder/apply", { data }); toast("Active resume updated", "good"); } catch (e) { fail(e); }
      }, text: "Use as active resume" }),
      h("button", { class: "btn sm", onclick: async () => {
        if (!(await confirmDialog({ title: "Import from your active resume?", message: "This replaces what is in the form with a best-effort reading of your uploaded file. Check every section afterwards.", confirmLabel: "Import" }))) return;
        try { const r = await post("/api/resume/builder/import", {}); data = r.data; buildForm(); renderPreview(); toast(r.note); } catch (e) { fail(e); }
      }, text: "Import active resume" }), status),
    h("div", { class: "row wrap" }, h("span", { class: "muted small", text: "Download:" }),
      h("button", { class: "btn sm", onclick: () => { try { frame.contentWindow.focus(); frame.contentWindow.print(); } catch { toast("Open the HTML download and print it from your browser", "bad"); } }, text: "PDF (print)" }),
      h("button", { class: "btn sm", onclick: () => exportAs("html", "html", "text/html"), text: "HTML" }), h("button", { class: "btn sm", onclick: () => exportAs("md", "md", "text/markdown"), text: "Markdown" }),
      h("button", { class: "btn sm", onclick: () => exportAs("txt", "txt"), text: "Text" }), h("button", { class: "btn sm", onclick: () => exportAs("json", "json", "application/json"), text: "JSON" })),
    h("div", { class: "grid g2" }, h("label", { class: "f" }, "Tailor to a saved job", jobSel), h("label", { class: "f" }, "Or an advert", paste)));

  mount(body, h("div", { class: "split" },
    h("div", { class: "col" }, form), h("div", { class: "col sticky" }, toolbar, problems, report, frame)));
  renderPreview();
}
void empty; void copyText; void overlay; void clear;
