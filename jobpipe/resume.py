"""Resume parsing.

Derives a skills list from an actual resume file instead of a hand-maintained
list in config.yaml. Plain text and Markdown work with no dependencies; PDF and
DOCX work if `pypdf` / `python-docx` happen to be installed.

Nothing here invents facts: it only reports terms that literally appear in the
document, plus contact details that can be regexed out.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from .config import Config


class ResumeError(Exception):
    pass


#: Canonical spellings for common skills. Matching is case-insensitive; the
#: canonical form is what gets reported. Short, ambiguous tokens ("Go", "R",
#: "C") are deliberately excluded because they match ordinary prose.
VOCAB: Tuple[str, ...] = (
    # languages
    "Python", "SQL", "Bash", "Shell", "Java", "Scala", "Kotlin", "Golang",
    "Rust", "TypeScript", "JavaScript", "Ruby", "PHP", "C#", "C++", "Swift",
    # data processing
    "Spark", "PySpark", "Kafka", "Flink", "Hadoop", "Hive", "Presto", "Trino",
    "Airflow", "Dagster", "Prefect", "dbt", "Pandas", "NumPy", "Polars",
    "ETL", "ELT", "Parquet", "Avro", "Protobuf", "Delta Lake", "Iceberg",
    # storage and warehouses
    "Snowflake", "BigQuery", "Redshift", "Databricks", "PostgreSQL", "MySQL",
    "SQL Server", "Oracle", "MongoDB", "Redis", "Elasticsearch", "ClickHouse",
    "DuckDB", "Cassandra", "DynamoDB", "Neo4j",
    "Data warehouse", "Data modelling", "Dimensional modelling", "Data lake",
    # cloud and platform
    "AWS", "GCP", "Azure", "S3", "Lambda", "ECS", "EKS", "Glue", "Athena",
    "EMR", "Kinesis", "SQS", "SNS", "Pub/Sub", "Step Functions",
    "Terraform", "Pulumi", "CloudFormation", "Docker", "Kubernetes", "Helm",
    "ArgoCD", "GitHub Actions", "GitLab CI", "Jenkins", "CircleCI", "CI/CD",
    "Linux", "Unix", "Git",
    # web / services
    "Django", "Flask", "FastAPI", "React", "Node.js", "Spring", "Rails", ".NET",
    "REST", "GraphQL", "gRPC", "RabbitMQ",
    # ml
    "Machine learning", "Deep learning", "Scikit-learn", "PyTorch",
    "TensorFlow", "XGBoost", "MLflow", "NLP", "LLM", "Forecasting",
    # analytics and viz
    "Tableau", "Power BI", "Looker", "Superset", "Metabase", "Grafana",
    "Prometheus", "Datadog", "Sentry", "A/B testing", "Statistics",
    # process
    "Agile", "Scrum", "Kanban", "Jira", "Data governance", "Data quality",
    "Unit testing", "TDD", "Code review",
)

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]{2,}")
_URL_RE = re.compile(r"https?://[^\s)>\"]+")
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "fifteen": 15,
}
_YEARS_RE = re.compile(
    r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen)"
    r"\s*\+?\s*years?\b",
    re.IGNORECASE,
)


def read_text(path: Path) -> str:
    """Read a resume as plain text, or raise ResumeError with a remedy."""
    if not path.exists():
        raise ResumeError("resume not found: %s" % path)
    suffix = path.suffix.lower()
    if suffix in (".md", ".markdown", ".txt", ".text", ""):
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore
        except ImportError:
            raise ResumeError(
                "reading PDF resumes needs pypdf: pip install pypdf (or point "
                "profile.resume at a .md/.txt copy)"
            )
        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if suffix == ".docx":
        try:
            import docx  # type: ignore
        except ImportError:
            raise ResumeError(
                "reading DOCX resumes needs python-docx: pip install python-docx "
                "(or point profile.resume at a .md/.txt copy)"
            )
        document = docx.Document(str(path))
        return "\n".join(p.text for p in document.paragraphs)
    raise ResumeError("unsupported resume format %r (use .md, .txt, .pdf, .docx)" % suffix)


def _term_present(haystack: str, term: str) -> bool:
    """Boundary-aware search that tolerates symbols like c++ and c#."""
    needle = term.lower()
    start = 0
    while True:
        index = haystack.find(needle, start)
        if index == -1:
            return False
        before = haystack[index - 1] if index > 0 else " "
        end = index + len(needle)
        after = haystack[end] if end < len(haystack) else " "
        if not before.isalnum() and not after.isalnum():
            return True
        start = index + 1


def extract_skills(text: str, vocabulary: Sequence[str] = VOCAB) -> List[str]:
    lowered = (text or "").lower()
    found: List[str] = []
    seen = set()
    for term in vocabulary:
        key = term.lower()
        if key in seen:
            continue
        if _term_present(lowered, term):
            seen.add(key)
            found.append(term)
    return found


def extract_facts(text: str) -> Dict[str, Any]:
    body = text or ""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    name = ""
    for line in lines[:4]:
        cleaned = line.lstrip("#*->\u2022 \t").strip()
        if (
            cleaned
            and len(cleaned) <= 60
            and not any(ch.isdigit() for ch in cleaned)
            and "@" not in cleaned
        ):
            name = cleaned
            break
    emails = _EMAIL_RE.findall(body)
    links = []
    for url in _URL_RE.findall(body):
        cleaned = url.rstrip(".,;")
        if cleaned not in links:
            links.append(cleaned)
    years = None
    for token in _YEARS_RE.findall(body):
        value = int(token) if token.isdigit() else _NUMBER_WORDS.get(token.lower(), 0)
        if value and (years is None or value > years):
            years = value
    return {
        "name": name,
        "email": emails[0] if emails else "",
        "links": links,
        "years_experience": years,
        "characters": len(body),
    }


_CACHE: Dict[Tuple[str, float, Tuple[str, ...]], List[str]] = {}

_CANONICAL: Dict[str, str] = {term.lower(): term for term in VOCAB}


def display_skill(skill: str) -> str:
    """Canonical spelling for a skill string: 'sql' -> 'SQL', 'dbt' -> 'dbt'."""
    text = str(skill).strip()
    return _CANONICAL.get(text.lower(), text)


def vocabulary(cfg: Config) -> Tuple[str, ...]:
    """The skill/keyword vocabulary for this config.

    The built-in list is tech-flavoured. For another field, set in config.yaml:

        vocabulary:
          replace_builtin: true       # ignore the built-in tech list entirely
          terms: ["Triage", "Cannulation", "Safeguarding"]

    `profile.extra_skills` keeps working and is always added on top.
    """
    block = cfg.vocabulary or {}
    replace = str(block.get("replace_builtin", False)).strip().lower() in ("1", "true", "yes", "on")
    base: Tuple[str, ...] = () if replace else tuple(VOCAB)
    terms = tuple(str(t).strip() for t in (block.get("terms") or []) if str(t).strip())
    extra = tuple(str(t).strip() for t in (cfg.profile.get("extra_skills") or []) if str(t).strip())
    seen = set()
    merged: List[str] = []
    for term in base + terms + extra:
        if term.lower() not in seen:
            seen.add(term.lower())
            merged.append(term)
    return tuple(merged)


def skills_from_file(path: Path, cfg: Config) -> List[str]:
    """Skills found in the resume, cached by path + mtime + vocabulary."""
    vocab = vocabulary(cfg)
    key = (str(path), path.stat().st_mtime, vocab)
    cached = _CACHE.get(key)
    if cached is not None:
        return list(cached)
    text = read_text(path)
    skills = extract_skills(text, vocab)
    _CACHE[key] = skills
    return list(skills)


def profile_skills(cfg: Config, strict: bool = False) -> List[str]:
    """Config `profile.skills` merged with anything found in `profile.resume`."""
    cached = cfg.cache.get("profile_skills")
    if cached is not None:
        return list(cached)

    explicit = [str(s).strip() for s in (cfg.profile.get("skills") or []) if str(s).strip()]
    resume_path = str(cfg.profile.get("resume") or "").strip()
    if not resume_path:
        cfg.cache["profile_skills"] = explicit
        return list(explicit)
    try:
        parsed = skills_from_file(cfg.resolve(resume_path), cfg)
    except ResumeError:
        if strict:
            raise
        parsed = []
    known = {s.lower() for s in explicit}
    merged = list(explicit)
    for skill in parsed:
        if skill.lower() not in known:
            known.add(skill.lower())
            merged.append(skill)
    cfg.cache["profile_skills"] = merged
    return list(merged)
