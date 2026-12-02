import { get, post, h, mount, icon, fail, toast, pageHead, field, textInput, textArea, selectInput, chips, checkbox, download, copyText, debounce, spinner, loading } from "./core.js";

export async function render(root, params, { go }) {
  mount(root, loading());
  const cfg = (await get("/api/config")).data;
  const jobs = await get("/api/jobs?limit=80");
  let input = await get("/api/letter/prefill" + (params.job ? "?job_id=" + encodeURIComponent(params.job) + (params.search ? "&search=" + encodeURIComponent(params.search) : "") : ""));
  let latest = null;
  const frame = h("iframe", { class: "preview", sandbox: "allow-same-origin", title: "Letter preview", style: "height:640px" });
  const status = h("span", { class: "muted small" });
  const notes = h("div");
  const formBox = h("div", { class: "col" });
  let seq = 0;

  const generate = async () => {
    const mine = ++seq; mount(status, spinner(), " writing");
    try {
      const r = await post("/api/letter/generate", { input, placeholders: true });
      if (mine !== seq) return;
      latest = r; frame.src = r.preview_url; status.textContent = "";
      mount(notes,
        h("div", { class: "row wrap" }, h("span", { class: "badge " + (r.word_count > 380 ? "warn" : "good"), text: r.word_count + " words" }), r.matched_skills.length ? h("span", { class: "badge accent", text: "mentions " + r.matched_skills.slice(0, 5).join(", ") }) : h("span", { class: "badge", text: "no skill overlap claimed" })),
        r.warnings.length ? h("div", { class: "alert warn" }, icon("alert"), h("div", {}, r.warnings.map((w) => h("div", { text: w })))) : h("div", { class: "alert good" }, icon("check"), h("div", { text: "Ready to read through and send." })),
        r.job_terms_missing.length ? h("div", { class: "small muted" }, "The advert stresses these, but your inputs do not: ", h("span", { style: "color:var(--text)", text: r.job_terms_missing.slice(0, 10).join(", ") }), ". Mention them only if true.") : null);
    } catch (e) { if (mine === seq) { status.textContent = ""; fail(e); } }
  };
  const changed = debounce(generate, 600);
  const bind = (obj, key, opts = {}) => textInput(obj[key], { ...opts, onInput: (v) => { obj[key] = v; changed(); } });

  const build = () => {
    const jobSel = h("select", { "aria-label": "Fill from a saved job" }, h("option", { value: "" }, "Type the details myself"), jobs.jobs.map((j) => h("option", { value: j.job_id + "|" + j.search, selected: String(params.job) === String(j.job_id) }, j.title + " — " + j.company)));
    jobSel.addEventListener("change", async () => {
      if (!jobSel.value) return;
      const [id, search] = jobSel.value.split("|");
      try { const keep = { tone: input.tone, length: input.length, achievements: input.achievements, motivation: input.motivation, years: input.years, availability: input.availability }; input = { ...(await get("/api/letter/prefill?job_id=" + id + "&search=" + encodeURIComponent(search))), ...keep }; build(); generate(); } catch (e) { fail(e); }
    });
    mount(formBox,
      h("div", { class: "card flat col" }, h("h3", { text: "The job" }), h("label", { class: "f" }, "Start from", jobSel),
        h("div", { class: "grid g2" }, field("Job title", bind(input.job, "title")), field("Company", textInput(input.recipient.company, { onInput: (v) => { input.recipient.company = v; changed(); } }))),
        h("div", { class: "grid g2" }, field("Hiring manager (optional)", bind(input.recipient, "name", { placeholder: "Ms Patel" })), field("Location", bind(input.job, "location"))),
        field("Job advert (lets the letter pick what to stress)", textArea(input.job.description, { rows: 6, onInput: (v) => { input.job.description = v; changed(); } }))),
      h("div", { class: "card flat col" }, h("h3", { text: "What you bring" }),
        field("Your skills", chips(input.skills, (v) => { input.skills = v; changed(); }), "Prefilled from your resume. Only skills you list can be claimed."),
        h("div", { class: "grid g2" }, field("Years of experience", bind(input, "years", { placeholder: "5" })), field("Available to start", bind(input, "availability", { placeholder: "from 1 March" }))),
        field("Your achievements (one per line)", textArea((input.achievements || []).join("\n"), { rows: 4, placeholder: "I cut report time from 4 hours to 40 minutes by …", onInput: (v) => { input.achievements = v.split("\n").map((s) => s.trim()).filter(Boolean); changed(); } }), "Your own words, with numbers. The letter never invents these."),
        field("Why this company", textArea(input.motivation, { rows: 3, placeholder: "One or two sentences only you can write.", onInput: (v) => { input.motivation = v; changed(); } }))),
      h("div", { class: "card flat col" }, h("h3", { text: "Style" }),
        h("div", { class: "row wrap" }, h("div", { class: "seg", role: "group", "aria-label": "Tone" }, ["formal", "warm", "direct"].map((t) => h("button", { "aria-pressed": String(input.tone === t), onclick: () => { input.tone = t; build(); generate(); }, text: t }))),
          h("div", { class: "seg", role: "group", "aria-label": "Length" }, ["short", "standard"].map((t) => h("button", { "aria-pressed": String(input.length === t), onclick: () => { input.length = t; build(); generate(); }, text: t }))))),
      h("div", { class: "card flat col" }, h("h3", { text: "Right to work (optional)" }),
        checkbox("Add a sentence about visa or right to work", input.visa.include, (v) => { input.visa.include = v; changed(); }),
        checkbox("I need sponsorship", input.visa.needs_sponsorship, (v) => { input.visa.needs_sponsorship = v; changed(); }),
        field("Or write your own sentence", textArea(input.visa.statement, { rows: 2, onInput: (v) => { input.visa.statement = v; changed(); } }))),
      h("div", { class: "card flat col" }, h("h3", { text: "From" }),
        h("div", { class: "grid g2" }, field("Your name", bind(input.sender, "name")), field("Email", bind(input.sender, "email", { type: "email" }))),
        h("div", { class: "grid g2" }, field("Phone", bind(input.sender, "phone")), field("Location", bind(input.sender, "location"))),
        field("Links", chips(input.sender.links, (v) => { input.sender.links = v; changed(); }))));
  };
  build();

  const save = async (fmt) => { try { const r = await post("/api/letter/save", { input, format: fmt }); toast("Saved to out/" + r.path, "good"); } catch (e) { fail(e); } };
  const slug = () => ((input.recipient.company || "company") + "-" + (input.job.title || "letter")).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50);
  const toolbar = h("div", { class: "card tight col" },
    h("div", { class: "row wrap" }, h("button", { class: "btn sm primary", onclick: () => latest && copyText(latest.text) }, icon("copy", 14), "Copy text"),
      h("button", { class: "btn sm", onclick: () => latest && download(slug() + ".txt", latest.text) }, "Text"), h("button", { class: "btn sm", onclick: () => latest && download(slug() + ".md", latest.markdown, "text/markdown") }, "Markdown"),
      h("button", { class: "btn sm", onclick: () => latest && download(slug() + ".html", latest.html, "text/html") }, "HTML"),
      h("button", { class: "btn sm", onclick: () => { try { frame.contentWindow.focus(); frame.contentWindow.print(); } catch { toast("Download the HTML and print that", "bad"); } }, text: "PDF (print)" }),
      h("button", { class: "btn sm", onclick: () => save("md") }, "Save to out/letters"), status));
  mount(root, h("div", { class: "col" }, pageHead("Cover letters", "Written from your facts and the advert. It never makes up experience; gaps are marked [like this]."),
    h("div", { class: "split" }, formBox, h("div", { class: "col sticky" }, toolbar, notes, frame))));
  generate();
  void cfg; void go;
}
