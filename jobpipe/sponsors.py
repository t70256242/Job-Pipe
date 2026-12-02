"""Match employers against a published sponsor register.

The UK Home Office publishes `register-of-licensed-sponsors-workers` as a CSV.
Download it once, import it, and every listing can be tagged "on the register"
or not. That is a fact about the employer, not a guess from advert wording.

Matching is deliberately strict: names are normalised (case, punctuation, legal
suffixes) and compared exactly. Fuzzy matching would produce confident
false positives about immigration status, which is the last thing worth being
wrong about.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import List, Sequence, Tuple

#: Legal-form and country tails that are safe to drop when they END a name.
#: Words such as "group", "holdings" or "company" are deliberately NOT here:
#: "Acme Group" and "Acme" are not provably the same licensed employer, and
#: dropping them let unrelated companies collide on one key.
_LEGAL_SUFFIXES = {
    "ltd",
    "limited",
    "plc",
    "llp",
    "llc",
    "lp",
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "gmbh",
    "ag",
    "bv",
    "nv",
    "sa",
    "sas",
    "sarl",
    "oy",
    "ab",
    "as",
    "aps",
    "co",
    "uk",
    "gb",
}

_NON_WORD = re.compile(r"[^a-z0-9 ]+")


def normalise(name: str) -> str:
    """'Acme Data Ltd.' -> 'acme data'.

    Only a leading "the" and *trailing* legal/country tokens are removed, and
    never so many that nothing is left: a name made only of suffix words keeps
    them.
    """
    text = _NON_WORD.sub(" ", (name or "").lower())
    tokens = [token for token in text.split() if token]
    if tokens and tokens[0] == "the" and len(tokens) > 1:
        tokens = tokens[1:]
    trimmed = list(tokens)
    while len(trimmed) > 1 and trimmed[-1] in _LEGAL_SUFFIXES:
        trimmed.pop()
    return " ".join(trimmed)


def _name_column(header: Sequence[str]) -> int:
    for index, cell in enumerate(header or []):
        lowered = (cell or "").strip().lower()
        if "organisation name" in lowered or "organization name" in lowered:
            return index
        if "company" in lowered or "employer" in lowered:
            return index
    return 0


def parse_register(path: Path) -> List[Tuple[str, str]]:
    """Return [(organisation name, route)] from a register CSV."""
    rows: List[Tuple[str, str]] = []
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        sample = handle.read(8192)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(handle, dialect)
        header = next(reader, [])
        column = _name_column(header)
        route_column = next(
            (i for i, cell in enumerate(header) if "route" in (cell or "").lower()), None
        )
        for row in reader:
            if not row or len(row) <= column:
                continue
            name = (row[column] or "").strip()
            if not name:
                continue
            route = ""
            if route_column is not None and len(row) > route_column:
                route = (row[route_column] or "").strip()
            rows.append((name, route))
    return rows


def summarise(path: Path) -> str:
    rows = parse_register(path)
    if not rows:
        return "no organisations found in %s" % path
    return "%d organisations in %s" % (len(rows), path.name)
