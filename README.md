# jobpipe

A config-driven job search pipeline: pull listings from public job APIs and
company job boards, classify visa sponsorship, apply hard filters, score the
results against your profile, and generate application packets.

Everything about **what** to search for — roles, locations, seniority,
sponsorship requirements, sources, scoring weights — lives in `config.yaml`.
The code only knows **how** to fetch, filter, score and package.

It uses published endpoints, identifies itself in the User-Agent, and paces its
requests. It does not spoof fingerprints, rotate proxies, or solve challenge
pages, and it leaves the final submit to you.

---

## Running it

Requirements: **Python 3.9+**. Two dependencies (`requests`, `PyYAML`), no build
step, no database server — state lives in one SQLite file.

```powershell
cd jobpipeline
pip install -r requirements.txt
```

**1. Try it with no network** (30 seconds, proves the install):

```powershell
python -m jobpipe demo        # seed 8 sample listings
python -m jobpipe rank
python -m jobpipe packets --top 3
python -m jobpipe report
```

**2. Make it yours** — the only required edit is the profile at the top of
`config.yaml`:

```yaml
profile:
  name: "Your Name"
  email: "you@example.com"
  resume: "profiles/my_cv.md"   # optional; .md/.txt/.pdf/.docx
```

Searches, locations, sponsorship rules, sources and scoring all live in the same
file. Check what it resolved with:

```powershell
python -m jobpipe -v doctor
```

**3. Go live.** The first fetch downloads every enabled board and takes
**10–25 minutes**; later runs are the same, so run it in the background or via
`daily`:

```powershell
python -m jobpipe reset                    # drop the demo rows
python -m jobpipe import-sponsors data/sponsor-register.csv   # optional, see below
python -m jobpipe fetch
python -m jobpipe rank
python -m jobpipe shortlist                # writes out/shortlist.md
python -m jobpipe next                     # what to do next, with commands
```

**4. Day to day**, one command does the loop:

```powershell
python -m jobpipe daily
```

`daily` = doctor preflight → fetch → enrich → rank → hooks → report. Use
`--no-fetch` mid-day to rescore without re-downloading.

### Where things land

| Path | Contents |
|---|---|
| `data/jobs.sqlite` | All listings, matches, hooks, funnel state |
| `out/shortlist.md` | Ranked picks, deduplicated across searches |
| `out/rank-<search>.csv` | Machine-readable ranking per search |
| `out/packets/<search>/<id>-<slug>/` | Cover letter, CV brief, checklist, metadata |
| `out/assist/<id>-<slug>.user.js` | Browser fill script for one application |

Delete `data/` and `out/` at any time — they are generated.

### Sponsor register (optional but recommended)

Whether an employer can sponsor is public information. Download the CSV from
`gov.uk/government/publications/register-of-licensed-sponsors-workers`, then:

```powershell
python -m jobpipe import-sponsors data/sponsor-register.csv
```

It is ~11 MB (not shipped in the zip). Once imported, `show`, `shortlist`,
`brief` and the ranking itself use it — licensed sponsors score higher.

### Schedule it

```powershell
# Windows Task Scheduler: daily at 07:00
schtasks /create /tn "jobpipe daily" /tr "python -m jobpipe daily" /sc daily /st 07:00
```

Run it from the project directory, or pass `--config` an absolute path.

---

## Commands

| Command | What it does |
|---|---|
| `demo` | Seed 8 sample listings (`source=demo`) so the pipeline is testable offline |
| `fetch [--search NAME] [--source NAME]` | Pull listings from every enabled source and store them |
| `rank [--search NAME] [--min-score N] [--csv] [--json]` | Filter, score and store the match list |
| `list [--search] [--status] [--min-score] [--limit]` | Show ranked matches and their funnel status |
| `show JOB_ID` | Full detail for one job: description, visa evidence, score reasons |
| `packets [--search] [--top N] [--min-score F]` | Write cover letter, CV brief, checklist and metadata per job |
| `brief JOB_ID [--search]` | Print the CV tailoring brief for one job |
| `hooks [--search] [--top N] [--refresh] [--llm] [--dry-run]` | Generate and store per-job opening paragraphs |
| `assist JOB_ID [--search]` | Generate a browser fill script for that application |
| `daily [--no-fetch]` | `doctor` preflight → `fetch` → `enrich` → `rank` → `hooks` → `report` |
| `resume [--file PATH]` | Parse a resume file and show the skills it detects |
| `mark JOB_ID STATUS [--search] [--notes] [--follow-up-days N] [--no-followup]` | Move a job through the funnel; `applied` schedules a follow-up |
| `followups [--before DATE] [--search]` | Applications whose follow-up date has arrived (or will by DATE) |
| `snooze JOB_ID [--days N]` | Push that follow-up into the future (default 7 days) |
| `next [--search] [--limit N]` | Best roles you have not acted on, with the commands to proceed |
| `deadlines [--days N] [--search]` | Roles closing soon that you have not applied to |
| `report [--search]` | Funnel by status and by source, response rate, average days to reply |
| `sources` | Show which sources are enabled |
| `validate [--probe greenhouse:acme,...]` | Check that every board token resolves, and how many listings it has |
| `import-sponsors PATH` | Load the government sponsor register CSV |
| `discover URL [--probe]` | Find the Workday tenant/site behind a careers or job URL |
| `enrich [--search] [--top N]` | Fetch descriptions for matched Workday postings that lack them |
| `doctor` | Check config, credentials, data quality and pipeline state |
| `shortlist [--search] [--top N]` | Write `out/shortlist.md` — one table per search |
| `reset [--source demo] [--all]` | Delete stored jobs (and their matches) |
| `prune [--days N] [--include-acted] [--dry-run]` | Delete listings that closed more than N days ago |

Global flags: `--config PATH`, `--db PATH`, `-v` (prints the resolved config
before running).

Funnel statuses: `new → shortlisted → packet_ready → applied → replied →
interview → offer`, plus `rejected` and `skipped`.

---

## Tracking applications

Statuses are not just labels — the dates are recorded, which is what makes the
loop useful:

```powershell
python -m jobpipe mark 4541 applied        # stamps applied_at, schedules follow-up
python -m jobpipe followups                # what is due now
python -m jobpipe followups --before 2026-12-31   # what will be due
python -m jobpipe mark 4541 replied        # records the reply
python -m jobpipe report                   # response rate + avg days to reply
```

- `applied_at` is set once and preserved if you re-mark.
- `follow_up_at` defaults to `tracking.follow_up_days` (7); override per call
  with `--follow-up-days`, or skip it with `--no-followup`.
- `rejected`, `offer` and `skipped` clear the follow-up so it stops nagging.
- `snooze <id> --days 3` pushes a follow-up out without touching the status —
  for "I chased them, remind me next week".
- A job that matches several searches is listed once per job, at its furthest
  status.

`report` breaks the funnel down **by source** as well as by search:

```
applications by source:
  source            applied  replied   int.  response
  lever                   1        1      0      100%
```

A source that never replies is worth dropping from the watchlist; a search with
many applications and no replies usually means the keywords are too broad. Both
readings need a few weeks of data before they mean anything.

`report` also prints when the corpus was last refreshed
(`last fetch: 2026-11-29T14:33:24Z (1m ago)`), which is the quickest way to spot
a scheduled run that stopped happening.

---

## Application packets

`packets` writes one folder per job under `out/packets/<search>/`:

| File | Contents |
|---|---|
| `cover_letter.md` | Render of `templates/cover_letter.md` with the per-job hook |
| `cv_brief.md` | What the advert emphasises, what you cover, and the named gaps |
| `checklist.md` | Pre-submit steps with the posting link and visa position |
| `application.json` | Job data, score, reasons, visa label — machine-readable |

The CV brief is deterministic: every skill listed appears in the advert, in your
profile, or both. It quotes the requirement sentences it used, so you can
sanity-check the inference.

## Cover-letter hooks

The opening paragraph of each letter is generated per job, not reused:

| `hooks.mode` | Behaviour |
|---|---|
| `off` | `profile.hook` verbatim |
| `bank` | first matching entry in `hooks.bank`, else `profile.hook` |
| `extract` (default) | quote the most relevant sentence from the posting |
| `llm` | an OpenAI-compatible endpoint, falling back to `extract` |

`extract` never invents anything — it either quotes the advert or names
technologies that literally appear in it. It skips benefits/perks sentences and
strips section headings that get glued on when HTML is flattened.

```powershell
python -m jobpipe hooks --dry-run          # preview, store nothing
python -m jobpipe hooks                    # store (cached in the DB)
python -m jobpipe hooks --refresh          # regenerate
python -m jobpipe hooks --llm --top 10     # force LLM for ten jobs
```

Hooks are cached in the `hooks` table, so `packets` reuses them and does not
call out again. The LLM path needs `hooks.llm.api_key` (set
`OPENAI_API_KEY`, or point `base_url` at any compatible endpoint) and degrades
to `extract` on any error.

## Resume parsing

Instead of maintaining `profile.skills` by hand, point `profile.resume` at your
CV:

```yaml
profile:
  resume: "profiles/my_cv.md"
  extra_skills: ["LookML", "dlt"]   # optional vocabulary additions
```

`.md` and `.txt` work with no dependencies; `.pdf` needs `pypdf` and `.docx`
needs `python-docx`. Detected skills are merged with any explicit
`profile.skills` (which still win their position), and they feed both scoring
and the generated letters.

```powershell
python -m jobpipe resume                        # uses profile.resume
python -m jobpipe resume --file profiles/example_resume.md
```

It reports detected skills, email, links and years of experience, and lists
anything that appears only in the config — so you can see what the parser
missed and whether it is worth adding to `extra_skills`.

---

## Deadlines

`rank` reads application closing dates out of advert text — but only when a date
sits next to an explicit cue (`closing date`, `apply by`, `applications close`,
`deadline`). A bare date is far more often a founding year or a start date.

```
$ python -m jobpipe deadlines --days 30
  id closes       days company              title
 984 2026-11-29      0 Stripe               Account Executive, Platforms
7005 2026-12-01      2 Cloudflare           Senior Systems Engineer
 264 2026-12-10     11 Global Survivors Fund Systems and Digital Solutions Intern
```

The column also appears in `shortlist` (`closes: in 12d`) and in `show`.

Honest yield: only **22 of 7,653** adverts state a closing date (0.3%), and it
is mostly internships and graduate programmes that do. When it is absent, the
posting is the only source — `doctor` reports current coverage so you know what
you are working with.

Since most adverts omit it, you can record it yourself when you read the
posting:

```
python -m jobpipe mark 2591 shortlisted --deadline 2026-12-15
python -m jobpipe deadlines --days 45
  id closes        days company   title
2591 2026-12-15      16 Deliveroo Software Engineering Summer Internship 2027
```

## Reviewing the shortlist

```
python -m jobpipe next
```

The shortest path from "what should I do now" to doing it:

```
    id score visa reg company        title                              search
  4983  85.7 YES  no  Lemon.io       Senior Data Engineer              remote-no-sponsorship-needed
  7194  83.6 ?    yes Twilio         Staff Data Engineer               sponsored-anywhere

next up: Lemon.io - Senior Data Engineer
  python -m jobpipe brief 4983
  python -m jobpipe packets --search remote-no-sponsorship-needed --top 5
  python -m jobpipe assist 4983
  python -m jobpipe mark 4983 applied
```

It shows only roles you have not acted on, deduplicated across searches, and
prints the exact commands to take the next one through the pipeline.

```
python -m jobpipe shortlist --top 15
```

Writes `out/shortlist.md`: a **deduplicated top-10 across all searches**, then one
ranked table per search. A role that scores in several searches (a UK data role
that also qualifies as "sponsorship anywhere") appears once at its best score,
with the search it came from. Each row carries score, sponsorship, register
status, company, link, location, salary and closing date.

## Applying with the browser script

```powershell
python -m jobpipe assist 4541
```

Writes `out/assist/4541-<slug>.user.js`, a Tampermonkey/Violentmonkey
userscript scoped to that job's host. On the application page it opens a panel
with the prepared letter, a **Copy letter** button, and **Fill fields** — which
populates empty name, email, phone, LinkedIn, GitHub and website inputs using
native value setters so React/Vue forms register the change.

It never submits. You review, edit, and click submit yourself; that click is
what keeps the session a real one. Install: userscript manager → new script →
paste the file → save → open the job URL.

---

## How a listing flows

```
fetch ──► visa.classify ──► filters.evaluate ──► scoring.score_job ──► matches table
         (sponsors /        (hard drops:          (0..100 weighted)      (ranked list,
          no_sponsorship /   location, title,                            statuses,
          mixed / unknown)   seniority, salary,                          history)
                             sponsorship)
```

`rank` is idempotent: re-running it re-scores everything against the current
config. Matches you have already acted on keep their status; untouched ones
that no longer qualify are pruned.

It also **re-derives the visa label from the stored description when the
pattern set changes** — a hash of the patterns is stored with the database, so
editing them triggers exactly one re-classification pass and later runs reuse
the labels. Duplicate roles appearing on several sources are collapsed to the
best-scoring copy.

Each ranked list prints a **reasons** line, e.g.
`excluded location 1204, title unrelated to keywords 388, employer states no
visa sponsorship 41`. If a search returns too little, that line tells you which
filter to relax. `show <id>` explains an individual result.

### Closed listings

Jobs that disappear from a full-feed source are flagged on the next successful
fetch and drop out of the ranking with the reason `no longer listed by its
source`. If one reappears it is reopened automatically, so nothing is lost.

Only **company boards** count as evidence of absence. RemoteOK caps its response
at roughly 100 items and Arbeitnow is paginated, so a job missing from either is
a window artefact rather than a closure — those sources never close a listing. A
keyword search (Remotive, Adzuna, Jooble, USAJobs) cannot either, because not
being in a search result proves nothing. A fetch returning zero listings is also
ignored, so a transient API failure cannot mass-close the database.

There is a second guard for partial breakage: if a source returns fewer than
`fetch.close_guard_ratio` (default 0.5) of the listings it currently has, the
run assumes an API fault, prints a warning and closes nothing.

```
$ python -m jobpipe fetch --source remoteok
  remoteok           100 listings,    0 new, 48 no longer listed
```

Closed listings are kept so a reposted role revives with its history. To clear
out the ones that are definitely gone:

```
python -m jobpipe prune --dry-run        # what would go
python -m jobpipe prune                  # closed > tracking.closed_retention_days (30)
python -m jobpipe prune --days 7
```

Jobs you have applied to or progressed are never pruned unless you pass
`--include-acted`, so the funnel history survives.

### Locations

The shipped searches accept London, Manchester, Canary Wharf and a list of
larger UK cities (Edinburgh, Leeds, Birmingham, Bristol, Glasgow, Cardiff,
Belfast, Reading, Cambridge, Milton Keynes, Knutsford and others). That list
matters more than it looks: Lloyds' *Data & AI Apprenticeships* are in
Edinburgh, Leeds, Birmingham and Bristol, and were invisible until those cities
were added. Workday tenants also name buildings rather than cities — Barclays
lists "Canary Wharf, 1 Churchill Place" for London roles.

`location_priority` keeps the major cities ahead of the rest:

```yaml
locations: ["United Kingdom", "UK", "London", "Manchester", "Leeds", ...]
location_priority: ["London", "Manchester", "Canary Wharf"]
```

Scoring gives a preferred city 1.0, any other accepted city 0.7 and remote 0.8,
so a London role outranks an equivalent role in Leeds without excluding it.
Everything in `locations` still passes the filter.

### Salary

Structured salary fields are rare — about 1% of listings. So `fetch` also reads
the description text, which lifts coverage to roughly **32%** on a typical
corpus (UK adverts and US bands are usually written out even when the API has no
field).

Extraction is deliberately conservative: only amounts with a currency symbol or
a `k` suffix count, hourly/daily/monthly rates are rejected rather than
annualised, and anything under 10,000 is treated as noise. `python -m jobpipe
doctor` reports current coverage.

`salary_min` only drops listings whose *parsed* band is below your floor; an
unstated salary never counts as too low.

Comparisons are currency-aware. `salary.currency` sets what `salary_min` means,
and `salary.fx_rates` converts bands priced elsewhere:

```yaml
salary:
  currency: GBP
  fx_rates: {GBP: 1.0, USD: 0.79, EUR: 0.85, CHF: 0.89}
```

So a €60–70k role (≈£51–60k) is dropped by a £60k floor, while a $120–150k role
converts and passes. A currency with no rate is not compared at all rather than
guessed at. Rates are approximate and yours to edit.

Enabling **Adzuna** (free key) adds structured ranges on top, and is the only
source that does so reliably.

### Expected yield

A strict search returns single digits, not hundreds — that is the filters
working, not a bug. On a 16-company watchlist plus four keyword sources
(5,008 listings ingested), only 30 titles contained "data engineer" at all, and
3 of those were UK/London/remote.

If a search returns nothing, check the reasons line in this order:

1. `title unrelated to keywords` — widen `keywords` with adjacent titles
   (`"analytics engineer"`, `"data platform"`, `"data infrastructure"`,
   `"etl developer"`); exact phrases count, so "data platform" matches
   "Staff Data Engineer, AI Data Platform" but not "Data Engineer".
2. `location out of range` — add markets, or remove countries from
   `location_exclude`.
3. `no visa sponsorship` — expected for many UK postings; that is the point.
4. `title filter too strict` — try `title_filter: token` while exploring, then
   tighten again.

---

## Configuration

### Top level

| Key | Purpose |
|---|---|
| `http` | `user_agent`, `timeout`, `retries`, `parallel`, `max_workers` |
| `fetch` | `close_guard_ratio`, `close_guard_min` — when a short feed counts as an API fault |
| `tracking` | `follow_up_days` — how long after applying a follow-up becomes due |
| `paths` | `db`, `out`, `templates` (relative to the config file) |
| `profile` | Name, contact details, `headline`, `resume` path, `skills` — used for scoring and packets |
| `hooks` | `mode`, `bank`, `llm` — how the cover-letter opening is produced |
| `visa` | `extra_positive` / `extra_negative` regexes to extend the classifier |
| `defaults` | Inherited by every search; any search can override any key |
| `searches` | The named searches. Each gets its own ranking and packet folder |
| `scoring` | `recency_window_days` and component `weights` |
| `sources` | Per-source settings and `enabled` flags |

### Per-search keys

| Key | Default | Meaning |
|---|---|---|
| `keywords` | `[]` | Role phrases used for scoring and title relevance |
| `locations` | `[]` | Accepted locations (substring match) |
| `location_exclude` | `[]` | Rejected locations. Single words are token-matched, phrases substring-matched |
| `remote` | `any` | `any` / `only` / `exclude` |
| `salary_min` | `null` | Drop listings whose parsed ceiling is below this |
| `seniority_include` | `[]` | If set, title must contain one of these |
| `seniority_exclude` | `[]` | Drop titles containing any of these |
| `exclude_companies` | `[]` | Substring match on company name |
| `exclude_title_keywords` | `[]` | Substring match on title |
| `title_filter` | `domain` | `off` / `token` / `domain` — see below |
| `sources` | all enabled | Restrict this search to specific sources |
| `max_results` | `200` | Cap on stored matches |
| `min_score` | `40` | Display/storage floor |
| `extra_exclusions` | `[]` | Raw regexes tested against title+description |
| `visa` | inherited | See below |

**`title_filter`** decides whether a listing is even worth scoring:

- `domain` — a full keyword phrase must appear, or at least **two**
  non-generic keyword words must. Stops "Sales Engineer" and "Platform
  Security Engineer" matching "data engineer", while "Senior Data Engineer"
  and "Data Platform Engineer" still match.
- `token` — any keyword word may appear. Looser, more noise.
- `off` — no title check (use if your keywords are odd).

### Shipped searches

| Name | Purpose |
|---|---|
| `uk-data-engineering` | Data engineering titles, UK cities, sponsorship required |
| `remote-no-sponsorship-needed` | Remote roles where sponsorship is irrelevant |
| `senior-uk-sponsored` | Senior/staff/principal only |
| `sponsored-anywhere` | No geography limit; explicit sponsors ranked first |
| `internships` | Internships, placements, graduate schemes |
| `uk-data-adjacent` | Analytics, BI, data science — the roles next door |

Six searches over one corpus. Each has its own ranking and packet folder, and a
role that qualifies under several is listed once at its best score.

### Scoring components

| Component | Signal |
|---|---|
| `title` | Keyword phrase in the title, else partial token match |
| `skills` | Share of your profile skills named in the advert |
| `similarity` | TF-IDF cosine between your profile document and the advert |
| `recency` | Days since posting, decayed over `recency_window_days` |
| `location` | Location/remote fit |
| `visa` | Sponsorship label, amplified by `visa.boost` |
| `sponsor` | Whether the employer is on the imported sponsor register |

`similarity` is new and optional: it builds a TF-IDF index over the storedcorpus, renders your headline + skills + resume as one document, and scores each
candidate by cosine. It catches adverts that describe your work in different
words, which pure skill matching misses.

It is computed **only for rows that survive the hard filters**, and the index's
document frequencies come from the whole corpus (estimated from a 400-character
prefix per row), so a search with six candidates still gets stable weights. Raw
cosines run 0.03–0.15; `similarity_scale` maps that onto 0..1. Set the weight to
`0` to disable it and skip the computation entirely.

### Internships and graduate roles

Two things stop entry-level adverts matching: the inherited
`seniority_exclude` (which lists `intern`, `graduate`, `placement`) and keyword
precision — `"intern"` is a substring of "internal", and `"analyst"` alone
matches half the finance roles in London.

The shipped `internships` search handles both:

```yaml
- name: internships
  keywords: ["intern", "internship", "summer intern", "summer analyst",
             "industrial placement", "placement year", "graduate",
             "trainee", "apprentice"]
  seniority_exclude: []     # clear the inherited filter
  title_filter: domain      # phrase or two tokens, so "analyst" alone is not enough
  salary_min: null
  min_score: 20
```

That yields 9 roles on the current corpus — genuinely internship/graduate
titles, not "Senior Internal Auditor". Keep `salary_min: null`: intern bands are
annualised and often absent, so a floor mostly adds noise.

Note that most internships do **not** sponsor; the visa column in `shortlist`
tells you before you invest time.

### Visa / sponsorship

Every listing is labelled `sponsors`, `no_sponsorship`, `mixed` or `unknown`
from its description. A negated span is masked before the positive pass, so
*"does not offer visa sponsorship"* is not counted as an offer, and
*"sponsorship is not required"* is treated as `unknown` rather than a refusal.

Then per search:

```yaml
visa:
  needs_sponsorship: true      # do you need the employer to sponsor you?
  allow_unknown: true          # keep listings that never mention it?
  drop_explicit_refusals: true # drop "we cannot sponsor"?
  boost: 1.5                   # multiplier on the visa scoring weight
```

| `needs_sponsorship` | Behaviour |
|---|---|
| `true` | Refusals dropped (if configured); sponsors scored 1.0, unknown 0.5, mixed 0.4 |
| `false` | No visa filtering at all, and the visa component scores flat 0.6 so it cannot distort the ranking |

The three searches in the shipped config demonstrate both modes, plus a
seniority-restricted variant.

### Sources

| Source | Family | Notes |
|---|---|---|
| `remotive` | keyword | Remote-only feed, searched per keyword |
| `arbeitnow` | keyword | Paginated board, `pages` setting |
| `remoteok` | full feed | Returns everything; filtered locally |
| `greenhouse` | company board | `companies: [token, ...]` |
| `lever` | company board | `companies: [token, ...]` |
| `workable` | company board | `companies: [token, ...]` |
| `smartrecruiters` | company board | `companies: [token, ...]`, optional `details: true` |
| `ashby` | company board | `companies: [{org, name}]`; one request per org, full descriptions |
| `workday` | company board | `companies: [{tenant, site, wd?, name}]`; see below |
| `adzuna` | keyword | Needs `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` |
| `jooble` | keyword | Needs `JOOBLE_API_KEY` |
| `usajobs` | keyword | Needs `USAJOBS_API_KEY` / `USAJOBS_EMAIL` |

Credentials are read from environment variables via `${VAR}` interpolation, so
no secrets belong in `config.yaml`.

Board sources are fetched once per run even when several searches use them.
Set `prefilter: true` on a board if you want it filtered by keyword before
storage (faster, but the cache is bypassed).

Requests are paced by `delay` and run `workers` at a time within a board source
(default 3); different sources run concurrently under `http.parallel`. For
strictly sequential behaviour set `http.parallel: false` and `workers: 1`.

### Coverage limits

The watchlist was built by probing, not guessing: every token in `config.yaml`
was verified live with `validate`, and the counts in the comments are real.

What it **cannot** reach matters as much as what it can. Several of the largest
UK employers — Tesco, HSBC, NatWest, PwC, Deloitte, KPMG, Unilever, Rolls-Royce,
Santander — either use an in-house ATS or a Workday tenant whose site name did
not resolve when probed. Revolut, Starling, Onfido, Trainline and Zopa have no
public board at all.

Workday *is* supported (see above): AstraZeneca, Sky and Barclays are wired in,
which is how UK-enterprise roles first entered the pool. Coverage there is
limited by discovery, not capability — the site name has to be found, then
verified with `validate --probe`.

### Ashby employers

Ashby's public board API returns every posting with a full description in a
single request per organisation, which makes it the cheapest company-board
source here. UK-heavy, so it moves the needle more than adding more US
enterprise boards:

```yaml
ashby:
  enabled: true
  companies:
    - org: wayve          # ~151 postings
      name: Wayve
    - org: elevenlabs     # ~108
      name: ElevenLabs
    - org: faculty        # ~92
      name: Faculty
```

Wayve, ElevenLabs, Faculty, Quantexa, Trainline, Synthesia, Paddle,
Deliveroo, Marshmallow, Improbable, Cohere, Lovable, n8n, Lendable, Sentry,
Incident, Linear, Attio, Multiverse, Moneybox, Zilch, PostHog, Freetrade,
Plain, Beamery, TrueLayer, Griffin, Tractable, Legora, Perplexity, LangChain,
Supabase, Render, Sanity, WorkOS, Resend, Pinecone, Railway, Mintlify,
Speakeasy, Poolside, GitBook, Weaviate, Buffer, Clerk and Neon are wired in —
46 orgs, ~1,870 postings. Adding one is a single line;
`validate --probe ashby:<org>` checks it first.

This source is worth more than the enterprise boards for a UK search: Beamery,
Moneybox and Paddle roles score above 58 where the enterprise boards produced
almost nothing in the same band.

### Workday employers

Workday runs most large UK employers, and its careers sites call a public JSON
endpoint (`/wday/cxs/{tenant}/{site}/jobs`). That is what the `workday` source
uses — the same endpoint the company's own site uses, no evasion involved.

```yaml
workday:
  enabled: true
  companies:
    - tenant: pwc
      site: CRM_Experienced_Careers_Site
      name: PwC
    - tenant: gsk
      site: GSKCareers
      wd: wd5                  # not every tenant is on wd3
      name: GSK
    - tenant: lbg
      site: lbg_Careers
      name: Lloyds Banking Group
    # astrazeneca, sky, barclays, rollsroyce, unilever, santander also wired in
  pages: 50
  detail_cap: 150     # description fetches per company
```

The `tenant` and `site` come straight from the careers URL:
`{tenant}.wd3.myworkdayjobs.com/{site}`. Check a candidate before adding it:

```
python -m jobpipe validate --probe workday:pwc/CRM_Experienced_Careers_Site
  workday  pwc/CRM_Experienced_Careers_Site  1801  ok
```

**Finding them.** Neither part is derivable — Lloyds' tenant is `lbg`, not
"lloydsbanking", and PwC's site is `CRM_Experienced_Careers_Site`. Point
`discover` at any page that links to the employer's jobs:

```
$ python -m jobpipe discover "https://www.lloydsbankinggroup.com/careers/job-search/workday-job.167301.html" --probe
found 1 Workday reference(s):

      - tenant: lbg
        site: LBG_Careers
        # 109 postings
```

It also works on an individual job advert URL. If the page is JavaScript
rendered it returns nothing — that is a fact about the page, not an error; use a
job advert instead of a careers landing page.

Workday is fetched under a page cap, so it is **never** treated as a complete
feed: a posting missing from one run is not marked closed.

Two quirks worth knowing:

- Workday blocks non-browser requests to the HTML site (406), so the host and
  site cannot be scraped — they have to be read off a careers page or a job ad.
  Site names are company-specific: a Barclays-style
  `External_Career_Site_<Company>` pattern matched none of twelve other UK
  tenants, so discovery means finding the URL and probing it.
- The listing endpoint carries no description, so details are fetched for the
  first `detail_cap` postings whose *titles* look relevant. The rest are stored
  with title and location only.

Because that cap leaves most Workday postings text-free, `enrich` fills the gap
for the ones that survived ranking — a few dozen requests instead of thousands:

```
$ python -m jobpipe enrich --top 12
enriched 12 of 12 candidate(s) - re-run rank to rescore
```

It re-runs visa classification, salary and deadline extraction on the new text,
so a role that looked like `visa: unknown` can become `sponsors` or
`no_sponsorship` before you spend time on it.

Workday also names **buildings** rather than cities — Barclays lists
"Canary Wharf, 1 Churchill Place" for London roles. Add such names to a search's
`locations` list (`"Canary Wharf"` is already there) or those roles are dropped
by the geography filter.

### Adding a company board

Open the company's careers page and read the token out of the URL:

- `boards.greenhouse.io/stripe` → `stripe`
- `jobs.lever.co/spotify` → `spotify`
- `apply.workable.com/acme` → `acme`
- `jobs.smartrecruiters.com/Acme` → `Acme`

Add it to the right `companies:` list. A 404 means the company does not use
that platform — the run continues and reports it.

Before adding a token, check it:

```powershell
python -m jobpipe validate --probe greenhouse:checkout.com,lever:spotify
```

`validate` with no arguments checks every token already in the config and
prints the listing count for each. The shipped watchlist was verified this way;
the counts are in the comments.

---

## Adding a source

Add a function with the signature `(fetcher, search) -> List[Job]` in
`jobpipe/sources.py` and register it:

```python
def myboard(f: Fetcher, s: Search) -> List[Job]:
    data = f.get_json("https://example.com/api/jobs")
    return [Job(source="myboard", external_id=str(r["id"]), ...) for r in data["jobs"]]

REGISTRY["myboard"] = myboard
```

`Fetcher.get_json` handles timeouts, retries, 429 back-off and JSON decoding.

---

## Extending

- **Better matching.** `score_job` in `scoring.py` takes components in 0..1 and
  weights; swap the `skills` component for embedding similarity (resume vs
  description) without touching the rest.
- **Better letters.** `hooks.mode` and the `hooks.bank` entries live in config;
  the LLM prompt is one function (`llm_hook`) if you want a different voice.
- **Human-in-the-loop submit.** `assist` generates a userscript that fills the
  form in your own logged-in browser tab; extend its field rules if a site uses
  unusual input names.

---

## Sponsor register

Whether an employer can sponsor at all is a public fact, not something to infer
from advert wording. Download the register from
`gov.uk/government/publications/register-of-licensed-sponsors-workers` and
import it once:

```
python -m jobpipe import-sponsors data/sponsor-register.csv
imported 126269 organisation(s) from sponsor-register.csv
```

From then on `show`, `shortlist` and `brief` report whether the employer is on
the register:

```
$ python -m jobpipe shortlist --search sponsored-anywhere
| # | score | visa | sponsor | company    | role                    |
| 1 |    88 | YES  | yes     | Twilio     | Staff Data Engineer     |
| 2 |    85 | ?    | no      | Jobgether  | Azure Data Engineer ... |
```

On the current corpus, **21 of 52** `sponsored-anywhere` matches were at licensed
sponsors.

Register status is also **scored** when `scoring.weights.sponsor` is non-zero
(default 10): a licensed employer scores 1.0 on that component, an unknown one
0.4 and an unlisted one 0.0. With the weight set it lifts Beamery above Moneybox
on a UK search — a verifiable sponsor is worth more than a better lexical match.
If no register is imported the component is neutral rather than penalising
everyone.

Two honest caveats:

- Matching is deliberately strict (normalised name, legal suffixes stripped).
  **"no" means the name did not match — not that they cannot sponsor.** Staffing
  agencies, trading names and rebrands all produce misses.
- The register is republished monthly. Re-import to refresh; nothing else in the
  pipeline depends on it.

## Health check

```
python -m jobpipe doctor
```

One pass over the things that break silently:

```
  WARN  profile.name still looks like the example ('Alex Example')
  ok    3 search(es) configured
  ok    7 source(s) enabled: remotive, arbeitnow, remoteok, greenhouse, lever...
  WARN  workable is enabled with an empty companies list
  ok    5020 job(s) stored, 48 no longer listed
  ok    description text looks complete
  info  1 matched job(s) have no hook yet - run `python -m jobpipe hooks`

6 ok, 1 info, 4 warning(s), 0 failure(s)
```

It checks placeholder profile details, unparseable resumes, searches missing
keywords or locations, keyed sources enabled without credentials, empty company
lists, template/output paths, and data quality — including a per-source count of
stub descriptions, which is how the Lever bug was found. Exit code is non-zero
only for failures, so it works as a pre-flight check in a scheduled run.

It also reports **config keys the loader does not recognise**, which matters
because unknown keys are silently ignored: a typo like `senority_exclude` would
otherwise look like it was filtering when it was doing nothing.

Two operational checks live here as well: a SQLite `integrity_check`, and the
age of the last fetch — more than two days old raises a warning, which catches a
cron job that quietly stopped running.

There is a **per-source** staleness check too. The global "last fetch" stays
fresh as long as *any* source works, so a single broken board would otherwise be
invisible:

```
WARN  source(s) not returning listings recently: greenhouse (9d)
```

Each source's newest `last_seen` is compared against a 7-day window.

---

## Tests

```powershell
python tests/smoke_test.py    # 110 unit checks, no network
python tests/cli_test.py      # end-to-end: real commands in a throwaway directory
```

`smoke_test.py` covers the sponsorship classifier (including negation edge
cases), salary parsing, hard filters, scoring, config inheritance, tracking,
resume parsing, hooks, the assist script, closed listings, pruning, the CV
brief, doctor, the funnel, similarity and the closure guard.

`cli_test.py` shells out to `python -m jobpipe` with its own config and
database: demo → rank → list → hooks → packets → brief → assist → mark →
followups → report → show → doctor → prune → validate → reset. It exists because
argument wiring, exit codes and cross-command state are exactly where unit tests
stay silent — it immediately found `reset --all` failing on a foreign key.

---

## Troubleshooting

| Symptom | Cause |
|---|---|
| `429` and slow runs | Rate limiting. Raise `delay` on that source; the fetcher already backs off |
| Board returns 404 | Wrong token, or the company does not use that platform |
| Zero matches after `rank` | `min_score` too high, `title_filter: domain` too strict for your keywords, or `location_exclude` is over-matching |
| Everything is `unknown` visa | The listing genuinely does not say; add phrasing to `visa.extra_positive` / `extra_negative` |
| Stale matches | `rank` prunes untouched rows; rows with a status are kept as history. `reset --all` starts over |

## The control panel

```
python -m jobpipe ui
```

opens a local web page that controls everything: roles, jobs, every pipeline command (with live
output), sources, your resume, cover letters, secrets, health checks and `config.yaml` itself.
It creates `config.yaml` from `config.example.yaml` the first time.

| Page | What it does |
|---|---|
| Dashboard | Funnel, follow-ups due, deadlines, best new matches, a first-run checklist |
| Roles | Add, edit, duplicate, park or delete the roles you hunt for (templates for other fields) |
| Jobs | Filter and sort every match, read the score reasons and visa evidence, track status and notes |
| Run | Every command as a safe form: fetch, rank, packets, hooks, reports, doctor, imports, reset |
| Sources & data | Switch sources on or off, edit their settings, import the sponsor register |
| Resume studio | Upload a resume, or build one with a live preview; tailor it to a job; set it as active |
| Cover letters | Write a letter from your facts and a job advert; copy, download or print to PDF |
| Settings | Profile, network, scoring, vocabulary, secrets, raw YAML with backups, health, generated files |

**Safety.** The server listens on `127.0.0.1` only. It prints a one-time link; opening it trades the
token for an HttpOnly, SameSite=Strict cookie, so only that browser gets in. Every change needs a
CSRF header and a same-origin `Origin`, the Host header must be the exact loopback address (DNS
rebinding), the page runs under a strict Content-Security-Policy with no inline script, and the
front-end never builds HTML from text (job adverts are third-party text). Commands run from a fixed
allowlist with typed, validated parameters and no shell. Secrets go to `.env` (mode 0600) and are
write-only: the panel can say a key is set but never shows it. Config edits are validated before they
are written, backed up, and atomic.

## One config file

`config.yaml` is the only configuration file and nothing is merged. `config.example.yaml` is the
documented template that ships with the project; `python -m jobpipe init` (or the control panel)
copies it to `config.yaml`, which is git-ignored because it holds your name and contact details.
API keys never go in it: put them in `.env` and refer to them as `${NAME}`.

## Looking for different roles

Each entry under `searches:` is one role you are hunting for, with its own keywords, locations,
seniority, salary floor, remote mode and visa rules. Add as many as you like and park any with
`enabled: false`. All roles are scored against the resume in `profile.resume`.

For a field outside tech, set `vocabulary:` (your own skill terms) and `matching:` (words that are
generic in your field), and pick sources that cover it: `adzuna` and `jooble` search broadly, while
the board sources only search the employers you list. `python -m jobpipe searches` lists what is
defined; the control panel's Roles page edits it. `config.example.yaml` ends the list with parked
templates for software, nursing, marketing, finance, teaching and "any remote role".

`doctor` warns when `profile.skills` lists something your resume never mentions, because those
entries are written into cover letters as experience you have.

## Resume and cover-letter generators (`docgen`)

`docgen/` is a standalone, standard-library-only package. It does not import the rest of jobpipe, so
you can copy the folder anywhere and use it by itself.

```
python -m docgen.resume init  my_resume.json
python -m docgen.resume build my_resume.json --format html --template modern -o resume.html
python -m docgen.resume tailor my_resume.json --job job_ad.txt -o tailored.html
python -m docgen.resume import old_resume.md -o my_resume.json

python -m docgen.letter init  letter.json
python -m docgen.letter build letter.json --format md -o letter.md
```

```python
from docgen import resume, letter
html = resume.render(data, "html", template="classic")        # classic | modern | compact
tailored, report = resume.tailor(data, advert_text)           # re-orders only; lists terms you lack
result = letter.generate({...})                               # .text .markdown .html .warnings
```

Neither generator invents anything. `tailor` only re-orders what you wrote. The letter claims only
skills you list and achievements you write, and where it has nothing to say it leaves a clearly
marked `[placeholder]` and reports it in `warnings`. The control panel's Resume studio and Cover
letters pages are front-ends for these two modules.

## Keeping personal data out of git

`.gitignore` excludes `config.yaml`, `.env`, everything in `profiles/` except the example resume,
`data/`, `out/`, databases, PDFs/DOCX and `.venv`. Tests use `tests/fixtures/` and never read your
real files.

After upgrading, run `python -m jobpipe rank` (stored visa labels are recomputed automatically) and
re-run `import-sponsors` (name matching is stricter, and `doctor` tells you if the register is stale).
