"""Objective-first check: every aim the paper states is traced through the whole manuscript (2026-11-30).

The paper's objectives are the basis of every other check: if the objectives talk about "transformational leadership", the methods
must measure it, the results must report it and the conclusion must answer it. This module

1. reads the aims: the general objective (services/objectives.py), the aim the abstract states, and every numbered specific objective
   or sub-problem with its sub-items ("1. What is the profile of the respondents in terms of: 1.1 gender; 1.2 age; ..."),
2. takes the key terms of each (the "apples": "transformational leadership", "marital status", "learning engagement"),
3. looks for them in the Methodology, the Results/Discussion and the Conclusion, and
4. reports an aim the paper never answers, quoting the aim itself.

It is a fixed rule (no AI), so the same paper always gets the same trace, and every finding can be checked by hand: the trace of
each objective (where its terms were found) is kept in the report's `pairing.objective_trace`.
"""
import re
from typing import Any, Dict, List, Optional

from services import objectives as _objectives

# Words that say nothing about WHAT is studied: question words, research verbs and the words every objective shares.
STOP = set("""
a an the of in on at to for by with and or as is are was were be been being there this that these those it its their his her they them
what which who whom whose how why when where whether if than then such other each both any all more most less much many very also from into
terms term level levels extent degree significant significance significantly relationship relationships relation difference differences
between among based finding findings study studies research respondents respondent participants participant subjects sample
may can could would should will shall does do did following specifically seek seeks sought answer answers sub problem problems
question questions determine determined identify identified assess assessed evaluate evaluated describe described examine examined
explore explored investigate investigated measure measured analyze analyzed analyse analysed compare compared aim aims aimed objective
objectives general specific purpose using used use proposed propose basis serve serves served will students student learners
perceived perception perceptions status kind type types way ways part parts toward towards regard regarding current given
had has have not no one two three four five six seven eight nine ten first second third fourth fifth main overall primary goal
tested test testing whether during within after before over under across group groups year years month months week weeks
""".split())
# Where an aim of the whole paper can be stated: an aim found in the methodology is about one step ("This pilot testing aimed to
# assess the reliability..."), not about what the paper studies.
AIM_ROLES = ("abstract", "objectives", "introduction", "body", "literature")
# An aim sentence must say it is this paper's aim; "CHED states that the main goal of teacher education is..." is background.
_OWN_AIM = re.compile(r"\b(?:this|the present|our|the)\s+(?:study|research|paper|thesis|capstone|project)\b|\bwe\b|\bthe researchers?\b|"
                      r"^\s*(?:general\s+|research\s+)?(?:objectives?|aims?|purpose)\s*:", re.IGNORECASE)
MIN_TERM_LETTERS = 3
GROUPS = {"methods": ("methodology",), "results": ("results", "discussion"), "conclusion": ("conclusion", "recommendations")}
_TOP = re.compile(r"^\s*(\d{1,2})\s*[.)]\s*(?!\d)(\S.*)$")               # "2. What is the leadership style ..."
_SUB = re.compile(r"^\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*[.)]?\s+(\S.*)$")   # "2.1. transformational leadership;"
_LETTER = re.compile(r"^\s*([a-h])\s*[.)]\s+(\S.*)$")                    # "a. to compare ..."
_STOP_LIST = re.compile(r"(?i)^\s*(?:statement of (?:the )?(?:null )?hypothes|hypothes|h0\d|ho\d|h\d\s*:|scope|significance|"
                        r"definition|conceptual|theoretical|research paradigm)")


def _stem(word: str) -> str:
    word = word.strip("'’-").lower()
    if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return word[:6]


def key_terms(text: str) -> List[str]:
    """The stems of the content words of an aim: what it studies, without question words, research verbs, numbers words and the
    names of places and institutions (a capitalised word inside the sentence: "Cebu", "Manila", "CHED"), which the results need
    not repeat."""
    words = re.findall(r"[A-Za-z][A-Za-z'’]*", (text or "").replace("-", " "))
    seen, terms = set(), []
    for position, word in enumerate(words):
        lower = word.lower().strip("'’")
        if len(lower) < MIN_TERM_LETTERS or lower in STOP:
            continue
        if position > 0 and word[0].isupper():
            continue
        stem = _stem(lower)
        if stem not in seen:
            seen.add(stem)
            terms.append(stem)
    return terms


def _normalized(text: str) -> str:
    return " " + re.sub(r"[-‐–—/’']", " ", (text or "").lower()) + " "


# A profile variable is reported by its values, not its name: "most respondents were female" answers "1.1 gender". Each stem may be
# found as itself or as one of these words (stems too).
VALUE_WORDS = {
    "gender": ("sex", "female", "male", "women", "men", "boy", "girl", "lgbt"), "sex": ("gender", "female", "male", "women", "men"),
    "age": ("aged", "year", "old", "younge", "oldest"), "marita": ("single", "marrie", "widow", "separa", "civil"),
    "civil": ("single", "marrie", "widow", "separa", "marita"), "income": ("₱", "php", "peso", "salary", "earn", "poor", "low"),
    "religi": ("cathol", "christ", "muslim", "islam", "iglesi", "advent", "protes", "born"), "educat": ("gradua", "colleg", "elemen",
    "school", "degree", "bachel", "master"), "occupa": ("employ", "work", "job", "unempl"), "sectio": ("class",),
}


def _has(stem: str, body: str) -> bool:
    return any(re.search(r"(?<![a-z])" + re.escape(word), body) for word in (stem,) + VALUE_WORDS.get(stem, ()))


def found_share(terms: List[str], text: str) -> float:
    """The share of the terms whose stem (or, for a profile variable, one of its value words) starts a word of the text."""
    if not terms:
        return 1.0
    body = _normalized(text)
    return sum(_has(term, body) for term in terms) / len(terms)


def is_found(terms: List[str], text: str) -> bool:
    """An aim of one or two terms needs all of them, three terms two of them, a longer aim half of them: a whole aim sentence is
    worded differently in every chapter, while a short variable ("marital status") is written the same way."""
    share = found_share(terms, text)
    return share >= 1.0 if len(terms) <= 2 else share >= 2 / 3 if len(terms) == 3 else share >= 0.4


def objective_items(text: str) -> List[Dict[str, Any]]:
    """The numbered specific objectives (or sub-problems) of an objectives section, each with its sub-items.

    Returns [{"number": "2", "line": <first line as written>, "text": <whole item>, "subs": [{"number": "2.1", "line", "text"}]}].
    A line that continues an item (it does not start a new number) is joined to it until the item ends with ? . : or ;."""
    items: List[Dict[str, Any]] = []
    current = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if _STOP_LIST.match(line):
            break   # the hypotheses, scope or definitions follow the objectives
        sub = _SUB.match(line)
        if sub and items and items[-1]["number"] == sub.group(1):
            current = {"number": f"{sub.group(1)}.{sub.group(2)}", "line": line, "text": sub.group(3)}
            items[-1]["subs"].append(current)
            continue
        top = _TOP.match(line) or _LETTER.match(line)
        if top and not sub:
            current = {"number": top.group(1), "line": line, "text": top.group(2), "subs": []}
            items.append(current)
            continue
        if current is not None and not re.search(r"[?.:;]\s*(?:and)?\s*$", current["text"]):
            current["text"] += " " + line    # the item goes on on the next line
        elif items:
            current = None
    # a list of fewer than two items is a sentence that happens to start with "1.", not a list of objectives
    return items if len(items) >= 2 else []


def _clean_item(text: str) -> str:
    return re.sub(r"[\s;,:?.]*(?:\band\b)?[\s;,:?.]*$", "", text).strip()


def _sections_by_group(sections, roles) -> Dict[str, List[int]]:
    found = {group: [] for group in GROUPS}
    for index, section in enumerate(sections):
        role = roles.get(section["name"]) or section.get("role")
        for group, group_roles in GROUPS.items():
            if role in group_roles:
                found[group].append(index)
    return found


def trace(sections: List[Dict[str, Any]], roles: Dict[str, str], general: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Where every stated aim of the paper is found. Each aim: {"kind", "number", "text", "section", "quote", "terms",
    "found": {group: bool}, "answered": bool}. "answered" = found in the Results/Discussion or the Conclusion."""
    groups = _sections_by_group(sections, roles)
    texts = {group: "\n".join(sections[i]["text"] or "" for i in indexes) for group, indexes in groups.items()}
    have = {group: bool(text.strip()) for group, text in texts.items()}
    aims: List[Dict[str, Any]] = []

    def add(kind, number, text, section, quote, terms, need=("results", "conclusion")):
        if not terms:
            return
        found = {group: is_found(terms, texts[group]) if have[group] else None for group in GROUPS}
        methods_share = found_share(terms, texts["methods"]) if have["methods"] else 1.0
        answered = any(found[group] for group in need if found[group] is not None) if any(have[g] for g in need) else None
        aims.append({"kind": kind, "number": number, "text": text, "section": section, "quote": quote, "terms": terms,
                     "found": found, "answered": answered, "methods_share": round(methods_share, 2)})

    def usable_aim(aim):
        """A whole sentence stating this paper's aim, in a part where the paper's aim is stated, with enough to look for."""
        sentence = (aim or {}).get("sentence") or ""
        role = roles.get((aim or {}).get("section")) or "body"
        return (bool(sentence) and role in AIM_ROLES and _OWN_AIM.search(sentence) is not None
                and re.search(r"[.?!)]\s*$", sentence) is not None and len(key_terms(sentence)) >= 3)

    if usable_aim(general):
        add("general", None, general["sentence"], general["section"], general["sentence"], key_terms(general["sentence"]))
    abstract = next((s for s in sections if (roles.get(s["name"]) or s.get("role")) == "abstract"), None)
    if abstract is not None and (not general or general["section"] != abstract["name"]):
        aim = _objectives.find_general_objective([abstract], {abstract["name"]: "objectives"})
        if aim and aim["sentence"] in (abstract["text"] or "") and usable_aim({**aim, "section": abstract["name"]}):
            add("abstract", None, aim["sentence"], abstract["name"], aim["sentence"], key_terms(aim["sentence"]))
    for section in sections:
        if (roles.get(section["name"]) or section.get("role")) != "objectives":
            continue
        for item in objective_items(section["text"]):
            if item["subs"]:
                for sub in item["subs"]:
                    if sub["line"] in section["text"]:
                        add("specific", sub["number"], _clean_item(sub["text"]), section["name"], sub["line"], key_terms(_clean_item(sub["text"])))
            elif item["line"] in section["text"]:
                add("specific", item["number"], _clean_item(item["text"]), section["name"], item["line"], key_terms(item["text"]))
    return {"aims": aims, "sections": {group: [sections[i]["name"] for i in indexes] for group, indexes in groups.items()}}


def public_trace(result: Dict[str, Any]) -> Dict[str, Any]:
    """The trace as the report keeps it: every aim, its terms and where they were found."""
    return {"sections": result["sections"],
            "aims": [{"kind": aim["kind"], "number": aim["number"], "text": aim["text"], "section": aim["section"],
                      "terms": aim["terms"], "found": aim["found"], "answered": aim["answered"]} for aim in result["aims"]]}


def unanswered(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The aims the paper never answers: not in the Results/Discussion nor in the Conclusion, while the paper has those parts.

    The Methodology is traced and shown, but never flagged: it says HOW ("the treatment group used the app"), not the outcome words
    of an aim ("improves achievement"), so a missing term there is no evidence of a problem (tested on 33 papers, 2026-11-30)."""
    return [{**aim, "where": "results"} for aim in result["aims"] if aim["answered"] is False]
