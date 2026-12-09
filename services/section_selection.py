"""Which sections of a manuscript a scan reads.

A person may ask for only some sections (for example the Abstract and the Objectives of the Study). The choice is a list of
section names, the same names `/api/manuscripts/outline` returns as `scan_sections`. It is applied once, right after the paper
is parsed and the sections a scan can compare are known; everything after that (the pairs, the model's ratings, the AI review,
the score, the recommendations, the preview and the citation audit) only ever sees the chosen sections, so an unchosen section
cannot appear anywhere in the report. A pair is compared only when both of its sections are chosen, because a pair is made
from the sections that are left.

No choice (None) means every section, exactly as a scan worked before this existed.
"""

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

MAX_SELECTED = 60
MAX_NAME_CHARS = 200
MIN_SECTIONS = 2   # a score is how well sections agree with each other, so one section has nothing to be compared with
NO_MATCH_MESSAGE = "None of the selected sections were found in this document. Choose sections from the list shown for it."
NOT_PAIRABLE_MESSAGE = ("The chosen sections have nothing to be compared with: Resync compares sections whose roles must agree, such as "
                        "the objectives and the conclusion, or the methodology and the results. Add a section that one of them can be "
                        "compared with, for example the Conclusion or the Results.")
TOO_FEW_MESSAGE = ("Choose at least two sections to scan: Resync scores how well sections agree with each other, "
                   "so one section on its own has nothing to be compared with.")


def normalize(name: Any) -> str:
    """A section name as it is compared: no repeat suffix such as " (2)", lower case, single spaces."""
    text = re.sub(r"\s*\(\d+\)$", "", str(name or "").strip())
    return " ".join(text.lower().split())


def clean_selection(value: Any) -> Optional[List[str]]:
    """The selection sent by a client (a list, or a JSON array in a form field) as a list of names, or None for "all sections".
    Unreadable input, an empty list and anything that is not a list all mean no choice was made."""
    if isinstance(value, (str, bytes)):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, (list, tuple)):
        return None
    names, seen = [], set()
    for item in value:
        if not isinstance(item, str):
            continue
        name = " ".join(item.split())[:MAX_NAME_CHARS]
        key = normalize(name)
        if key and key not in seen:
            seen.add(key)
            names.append(name)
    return names[:MAX_SELECTED] or None


def selection_key(selected: Optional[Iterable[str]]) -> Tuple[str, ...]:
    """A stable identity for a choice, so a rescan of the same text with another choice is not reported as unchanged."""
    return tuple(sorted({normalize(name) for name in selected or ()}))


def chosen(name: Any, selected: Optional[Iterable[str]]) -> bool:
    return selected is None or normalize(name) in {normalize(item) for item in selected}


def apply_selection(sections: List[Dict[str, Any]], excluded: List[Dict[str, Any]], selected: Optional[List[str]],
                    roles: Optional[Dict[str, str]] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """(sections, sections left out, info) once the choice is applied.

    `sections` are the compared sections in reading order and `excluded` the ones a scan never compares (the reference list,
    front matter, too short). Unchosen sections are dropped from both lists, so nothing about them is reported. `info` says what
    was asked for and what was found: `selected` (the names asked for), `scanned` (the compared sections kept), `not_found`
    (names that matched no section) and `references` (whether a chosen section is the reference list, which turns on the
    citation audit). `partial` says a comparable section was left out, so parts the report would normally call missing may simply not
    be chosen. With no choice every section stays and `info["active"]` is False."""
    roles = roles or {}
    if selected is None:
        return sections, excluded, {"active": False, "partial": False, "selected": None, "scanned": [s["name"] for s in sections],
                                    "not_found": [], "references": True}
    wanted = {normalize(name) for name in selected}
    kept = [section for section in sections if normalize(section["name"]) in wanted]
    left_out = [item for item in excluded if normalize(item["name"]) in wanted]
    present = {normalize(section["name"]) for section in sections} | {normalize(item["name"]) for item in excluded}
    references = any(roles.get(item["name"]) == "references" for item in excluded if normalize(item["name"]) in wanted)
    return kept, left_out, {
        "active": True,
        "partial": len(kept) < len(sections),   # some section that could be compared was left out
        "selected": list(selected),
        "scanned": [section["name"] for section in kept],
        "not_found": [name for name in selected if normalize(name) not in present],
        "references": references,
    }


def scannable_names(sections: List[Dict[str, Any]], excluded: List[Dict[str, Any]], roles: Optional[Dict[str, str]] = None) -> List[str]:
    """The names a person can choose from, in reading order: the sections a scan compares, and the reference list (choosing it
    turns on the citation audit). Front matter and sections too short to compare are not offered because they could not be scanned."""
    roles = roles or {}
    names = [section["name"] for section in sections]
    names += [item["name"] for item in excluded if roles.get(item["name"]) == "references"]
    return names
