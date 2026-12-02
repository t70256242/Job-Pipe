import { get, h, mount, icon, statusBadge, visaBadge, scoreBox, shortDate, ago, empty, runTask, fail, pageHead } from "./core.js";
import { openJob } from "./jobs.js";

const STATUS_COLOR = { new: "#5a8dee", shortlisted: "#8b7cf6", packet_ready: "#b07cf6", applied: "#e0a526", replied: "#4cc38a", interview: "#1fb58f", offer: "#15965f", rejected: "#d23f4a", skipped: "#a3acbf" };

function kpi(n, label, hint) {
  return h("div", { class: "card kpi" }, h("div", { class: "n", text: String(n) }), h("div", { class: "l", text: label }), hint ? h("div", { class: "hint", text: hint }) : null);
}

export async function render(root, params, { go }) {
  const o = await get("/api/overview");
  const page = h("div", { class: "col gap-lg" });
  page.appendChild(pageHead("Dashboard", "Where your search stands today.",
    h("button", { class: "btn", onclick: () => runTask("fetch", {}, { title: "Fetch listings" }).then(() => go("dashboard", { t: Date.now() })).catch(fail) }, icon("refresh"), "Fetch"),
    h("button", { class: "btn primary", onclick: () => runTask("daily", {}, { title: "Daily run" }).then(() => go("dashboard", { t: Date.now() })).catch(fail) }, icon("play"), "Daily run")));

  if (!o.config_ok) {
    page.appendChild(h("div", { class: "alert bad" }, icon("alert"), h("div", {}, h("b", { text: "config.yaml has a problem. " }), o.config_error, " ", h("a", { href: "#/settings?tab=yaml", text: "Open the YAML editor" }), ".")));
    mount(root, page); return;
  }
  const badge = document.getElementById("due-badge");
  if (badge) { badge.textContent = o.followups_due.length; badge.hidden = !o.followups_due.length; }

  if (o.literal_secrets && o.literal_secrets.length) {
    page.appendChild(h("div", { class: "alert warn" }, icon("shield"), h("div", {}, h("b", { text: "Keys written in config.yaml: " }), o.literal_secrets.join(", "), ". Move them to ", h("a", { href: "#/settings?tab=secrets", text: "Secrets" }), " and refer to them as ${NAME}.")));
  }

  const r = o.resume;
  const hasRoles = o.roles.some((x) => x.enabled);
  if (!o.jobs || !r.path || !r.exists) {
    const done = [!!(r.path && r.exists), hasRoles, o.jobs > 0, o.total_matches > 0];
    const step = (i, title, text, btn) => h("div", { class: "step " + (done[i] ? "done" : "") }, h("div", { class: "num" }, done[i] ? icon("check", 15) : String(i + 1)), h("div", { class: "grow" }, h("b", { text: title }), h("div", { class: "muted small", text })), done[i] ? null : btn);
    page.appendChild(h("div", { class: "card" }, h("div", { class: "section-title" }, h("h2", { text: "Get started" }), h("span", { class: "badge accent", text: done.filter(Boolean).length + " of 4" })),
      h("div", { class: "steps" },
        step(0, "Add your resume", "Upload one, or build it in the Resume studio. Every role is scored against it.", h("a", { class: "btn sm primary", href: "#/resume" }, "Open")),
        step(1, "Choose the roles you want", "Keywords, locations, salary, remote and visa rules for each role.", h("a", { class: "btn sm", href: "#/roles" }, "Edit roles")),
        step(2, "Fetch listings", "Pull jobs from your enabled sources. Try the demo data first if you like.", h("button", { class: "btn sm", onclick: () => runTask("demo", {}, { title: "Seed demo jobs" }).then(() => go("dashboard", { t: Date.now() })).catch(fail) }, "Seed demo")),
        step(3, "Rank matches", "Filter and score everything against your resume.", h("button", { class: "btn sm", onclick: () => runTask("rank", {}, { title: "Rank matches" }).then(() => go("dashboard", { t: Date.now() })).catch(fail) }, "Rank now")))));
  }

  const s = o.statuses;
  page.appendChild(h("div", { class: "grid g5" },
    kpi(o.jobs, "Jobs stored", o.closed ? o.closed + " closed" : "last fetch " + ago(o.last_fetch)),
    kpi(o.total_matches, "Matches", s.new + " new"),
    kpi(s.applied + s.replied + s.interview + s.offer, "Applications", o.avg_days_to_reply != null ? "reply in ~" + o.avg_days_to_reply.toFixed(1) + " days" : "no replies yet"),
    kpi(s.interview + s.offer, "Interviews & offers"),
    kpi(o.followups_due.length, "Follow-ups due", o.deadlines.length + " closing soon")));

  const total = Object.values(s).reduce((a, b) => a + b, 0) || 1;
  const bar = h("div", { class: "bar", role: "img", "aria-label": "Status breakdown" }, Object.entries(s).filter(([, n]) => n).map(([k, n]) => h("i", { style: "width:" + (100 * n / total) + "%;background:" + STATUS_COLOR[k], title: k + ": " + n })));
  const legend = h("div", { class: "legend" }, Object.entries(s).filter(([, n]) => n).map(([k, n]) => h("span", {}, h("span", { class: "dot", style: "background:" + STATUS_COLOR[k] }), k.replace("_", " ") + " ", h("b", { text: String(n) }))));

  const rolesCard = h("div", { class: "card" }, h("div", { class: "section-title" }, h("h2", { text: "Roles" }), h("a", { class: "right small", href: "#/roles", text: "Manage" })),
    o.per_search.length ? h("div", { class: "table-wrap", style: "border:0" }, h("table", {}, h("thead", {}, h("tr", {}, ["Role", "Matches", "Avg", "Best"].map((t) => h("th", { text: t })))),
      h("tbody", {}, o.per_search.map((p) => h("tr", { class: "click", onclick: () => go("jobs", { search: p.search }) }, h("td", {}, h("span", { class: "title", text: p.search })), h("td", { text: String(p.matches) }), h("td", { text: String(p.avg) }), h("td", {}, scoreBox(p.top))))))) : empty("No matches yet", "Run a fetch and rank to see results."));

  page.appendChild(h("div", { class: "grid g2" },
    h("div", { class: "card" }, h("div", { class: "section-title" }, h("h2", { text: "Pipeline" })), bar, legend),
    rolesCard));

  const jobRow = (j, extra) => h("div", { class: "item-click", onclick: () => openJob(j.job_id, j.search) }, scoreBox(j.score), h("div", { class: "grow" }, h("div", { class: "title", style: "font-weight:640", text: j.title }), h("div", { class: "muted small", text: j.company + (j.location ? " · " + j.location : "") })), extra);
  page.appendChild(h("div", { class: "grid g3" },
    h("div", { class: "card" }, h("h2", { class: "mb", text: "Best new matches" }), o.top.length ? h("div", { class: "list" }, o.top.map((j) => jobRow(j, visaBadge(j.visa_label)))) : empty("Nothing new", "Rank to refresh.")),
    h("div", { class: "card" }, h("h2", { class: "mb", text: "Follow-ups due" }), o.followups_due.length ? h("div", { class: "list" }, o.followups_due.map((j) => jobRow(j, h("span", { class: "badge warn", text: shortDate(j.follow_up_at) })))) : empty("All caught up", "Nothing to chase today.")),
    h("div", { class: "card" }, h("h2", { class: "mb", text: "Closing soon" }), o.deadlines.length ? h("div", { class: "list" }, o.deadlines.map((j) => jobRow(j, h("span", { class: "badge bad", text: shortDate(j.deadline) })))) : empty("No deadlines", "Add a closing date on a job to track it."))));

  if (o.funnel.length) {
    page.appendChild(h("div", { class: "card" }, h("h2", { class: "mb", text: "Which sources reply?" }), h("div", { class: "table-wrap", style: "border:0" }, h("table", {}, h("thead", {}, h("tr", {}, ["Source", "Applied", "Replies", "Interviews", "Offers"].map((t) => h("th", { text: t })))),
      h("tbody", {}, o.funnel.map((f) => h("tr", {}, h("td", { text: f.source }), h("td", { text: String(f.applied) }), h("td", { text: String(f.replies) }), h("td", { text: String(f.interviews) }), h("td", { text: String(f.offers) }))))))));
  }
  mount(root, page);
}
