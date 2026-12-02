"""Per-job cover-letter hooks.

Precedence, controlled by `hooks.mode` in config.yaml:

  off       use profile.hook verbatim (the old behaviour)
  bank      first matching entry from hooks.bank, else profile.hook
  extract   pick the most relevant sentence from the posting and quote it
  llm       ask an OpenAI-compatible endpoint, fall back to extract

The extract modes never invent anything: the hook either quotes the advert or
names technologies that literally appear in it.
"""

from __future__ import annotations

import json
import re
from typing import List, Optional, Sequence, Tuple

from .config import Config, Search
from .models import Job
from .resume import display_skill, profile_skills

_WS = re.compile(r"\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_NOISE = re.compile(
    r"(benefit|holiday|salary|pension|equity|equal opportunit|apply now|how to apply|"
    r"privacy|gdpr|we offer|perks|visa sponsor|no agencies|recruiters|"
    r"open positions?|we have \w+ open|currently,? we (?:have|are hiring)|"
    r"is hiring|are hiring|our clients?|on behalf of)",
    re.IGNORECASE,
)
_ROLE_CUE = re.compile(r"\b(you|you'll|you will|we are|we're|the role|this role|the team)\b", re.IGNORECASE)

#: Section labels that get glued onto the first sentence when HTML is
#: flattened ("About the role The Staff Data Engineer will ...").
_HEADING_RE = re.compile(
    r"^(?:"
    r"(?:an?\s+)?(?:overview\s+of\s+)?(?:this\s+|the\s+)?(?:role|job|position)"
    r"|about\s+(?:the\s+)?(?:role|job|position|team|us|you)"
    r"|role\s+overview|job\s+description|responsibilities"
    r"|link|description|overview|summary|about\s+the\s+company|who\s+we\s+are"
    r"|what\s+you(?:'ll|\s+will)\s+do|the\s+opportunity"
    r")(?=\s|:|-|\u2013|\u2014|$)",
    re.IGNORECASE,
)

_TERMINAL = (".", "?", "!", "...")


def _strip_heading(text: str) -> str:
    match = _HEADING_RE.match(text)
    if not match:
        return text
    rest = text[match.end() :].lstrip(" \t:-\u2013\u2014")
    if rest and rest[0].isupper():
        return rest
    return text


def _clean_quote(sentence: str) -> str:
    """A quotable sentence: heading removed, clipped, terminal punctuation kept."""
    text = _strip_heading(_WS.sub(" ", sentence or "").strip())
    if len(text) > 190:
        text = text[:190].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."
    if not text.endswith(_TERMINAL):
        text += "."
    return text


def _word(haystack: str, needle: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", haystack, re.IGNORECASE) is not None


def _clip(text: str, limit: int = 190) -> str:
    text = _WS.sub(" ", text or "").strip().strip('"')
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "..."


def _join(items: Sequence[str]) -> str:
    items = list(items)
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return "%s and %s" % (items[0], items[1])
    return "%s and %s" % (", ".join(items[:-1]), items[-1])


def template_hook(job: Job, cfg: Config) -> str:
    from string import Template

    raw = (cfg.profile or {}).get("hook") or (
        "The $title role at $company lines up with where I want to take my career."
    )
    return Template(str(raw)).safe_substitute(company=job.company, title=job.title)


def bank_hook(job: Job, cfg: Config) -> Optional[str]:
    from string import Template

    entries = (cfg.hooks or {}).get("bank") or []
    haystack = job.haystack
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        needles = entry.get("match") or []
        if isinstance(needles, str):
            needles = [needles]
        if any(str(n).lower() in haystack for n in needles if str(n).strip()):
            text = str(entry.get("text") or "").strip()
            if text:
                return Template(text).safe_substitute(company=job.company, title=job.title)
    return None


def _sentences(text: str) -> List[str]:
    cleaned = _WS.sub(" ", text or "")
    out = []
    for part in _SENTENCE_SPLIT.split(cleaned):
        sentence = _strip_heading(part.strip())
        if 20 <= len(sentence) <= 400:
            out.append(sentence)
    return out


def best_sentence(job: Job, search: Search, cfg: Config) -> Optional[str]:
    sentences = _sentences(job.description)
    if not sentences:
        return None
    skills = profile_skills(cfg)
    total = len(sentences)
    best: Optional[str] = None
    best_score = 0.0
    for index, sentence in enumerate(sentences):
        lowered = sentence.lower()
        score = 0.0
        if any(kw.lower() in lowered for kw in search.keywords or []):
            score += 3.0
        hits = sum(1 for skill in skills[:40] if _word(sentence, skill))
        score += min(hits, 3) * 1.5
        if job.company and job.company.lower() in lowered:
            score += 1.0
        if _ROLE_CUE.search(sentence):
            score += 0.5
        if index < total * 0.35:
            score += 1.5
        if _NOISE.search(sentence):
            score -= 3.0
        if score > best_score:
            best, best_score = sentence, score
    return best if best_score >= 2.0 else None


def extract_hook(job: Job, search: Search, cfg: Config) -> str:
    sentence = best_sentence(job, search, cfg)
    if sentence:
        quoted = _clean_quote(sentence)
        return (
            'What stands out in the posting is this: "%s" '
            "That is the kind of work I want to be doing next." % quoted
        )
    mentioned = [display_skill(s) for s in profile_skills(cfg) if _word(job.haystack, s)][:3]
    if mentioned:
        return (
            "The role's emphasis on %s matches the experience on my CV."
            % _join(mentioned)
        )
    return template_hook(job, cfg)


def llm_hook(job: Job, search: Search, cfg: Config) -> Optional[str]:
    """One sentence from an OpenAI-compatible chat endpoint. None on failure."""
    import requests

    block = (cfg.hooks or {}).get("llm") or {}
    api_key = str(block.get("api_key") or "").strip()
    if not api_key:
        return None
    base_url = str(block.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    model = str(block.get("model") or "gpt-4o-mini")
    max_words = int(block.get("max_words") or 35)
    timeout = float((cfg.raw.get("http") or {}).get("timeout", 30))

    skills = profile_skills(cfg)[:12]
    prompt = (
        "Role: %s at %s\nLocation: %s\n\nJob description excerpt:\n%s\n\n"
        "Candidate skills: %s\nCandidate summary: %s"
        % (
            job.title,
            job.company,
            job.location or "not stated",
            _WS.sub(" ", job.description or "")[:1600],
            ", ".join(skills) or "not stated",
            (cfg.profile or {}).get("headline") or "not stated",
        )
    )
    payload = {
        "model": model,
        "temperature": float(block.get("temperature", 0.4)),
        "messages": [
            {
                "role": "system",
                "content": (
                    "You write a single opening sentence for a job application. "
                    "Rules: first person; at most %d words; specific to this advert; "
                    "no greeting; no cliches such as 'passionate' or 'excited to'; "
                    "never invent achievements, numbers or facts that are not given. "
                    "Return only the sentence." % max_words
                ),
            },
            {"role": "user", "content": prompt},
        ],
    }
    try:
        resp = requests.post(
            base_url + "/chat/completions",
            headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
            data=json.dumps(payload),
            timeout=timeout,
        )
        resp.raise_for_status()
        content = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
    except (requests.RequestException, ValueError, IndexError, AttributeError):
        return None
    text = _WS.sub(" ", str(content or "")).strip().strip('"')
    if not text:
        return None
    words = text.split()
    if len(words) > max_words + 10:
        text = " ".join(words[: max_words + 10]).rstrip(",;:")
        text += "..."
    return text


def resolve(job: Job, search: Search, cfg: Config) -> Tuple[str, str]:
    """Hook text and its provenance, honouring `hooks.mode`."""
    mode = str((cfg.hooks or {}).get("mode") or "extract").strip().lower()
    if mode == "off":
        return template_hook(job, cfg), "template"
    if mode == "bank":
        text = bank_hook(job, cfg)
        return (text, "bank") if text else (template_hook(job, cfg), "template")
    if mode == "llm":
        text = llm_hook(job, search, cfg)
        return (text, "llm") if text else (extract_hook(job, search, cfg), "extract")
    return extract_hook(job, search, cfg), "extract"


def generate(job: Job, search: Search, cfg: Config, allow_llm: bool = False) -> Tuple[str, str]:
    """Hook for a packet/hook command: explicit LLM request overrides the mode."""
    if allow_llm:
        text = llm_hook(job, search, cfg)
        if text:
            return text, "llm"
    return resolve(job, search, cfg)
