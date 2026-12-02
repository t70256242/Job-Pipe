# Changes

## Fixed
- Visa classifier: a refusal repeated in one advert no longer flips the label to `mixed`;
  stored labels are recomputed on the next `rank` (`LOGIC_VERSION`).
- Salary parser: day and hourly rates are no longer read as annual pay; monthly/weekly are annualised.
- Sponsor matching: only a leading "the" and trailing legal/country tokens are stripped, so
  "Acme Group" and "Acme" no longer collide. Register version is tracked; `doctor` flags stale imports.
- Workday: paging no longer ends when `total` comes back as 0 after page one; failing tenants are
  reported as warnings; partial results are kept and never trigger closure marking.
  `detail_cap: 0` now really means zero.
- Userscript: refuses jobs with no URL (was `@match *://*/*`), strips control characters from header
  fields, fills the data blob last.
- Missing/unused imports (`Optional`, `Tuple`, others).
- User-Agent placeholder is replaced by your profile e-mail; `doctor` warns otherwise.
- Hooks: skips recruiter boilerplate, strips stray labels such as "Link"; softer fallback wording.

## Added
- One config file: `config.yaml` (git-ignored) created from `config.example.yaml` by `init`; no overlay, no merging. `.env` loader, `.env.example`, hardened `.gitignore`.
- `enabled: false` per search, `searches` command, parked templates for other fields.
- `vocabulary:` and `matching:` config sections; Workday role hint derived from your keywords.
- `doctor` check for skills your resume does not back.
- `tests/regression_test.py` and hermetic `tests/fixtures/`.

## Removed
- Personal name, e-mail, phone, links and resume; database, outputs, `.venv`, `.idea`.

## Control panel and generators
- `python -m jobpipe ui`: local web control panel (dashboard, roles, jobs, every command with live output,
  sources, resume studio, cover letters, secrets, raw YAML with backups, health, files). Loopback only,
  one-time launch token, SameSite=Strict session, CSRF + Origin + Host checks, strict CSP, allowlisted
  commands, write-only secrets, validated and backed-up config writes.
- `docgen/`: standalone resume and cover-letter generators (`python -m docgen.resume`, `python -m docgen.letter`).
- `jobpipe init`, per-role `enabled`, `searches` command.
- Fixed while testing: letter wording with no job title, importer mangling bold skill groups, plural terms
  reported as missing.
- 68 tests, including a live-server security suite.
