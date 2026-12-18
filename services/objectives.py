"""Finds a paper's general objective by its wording, whatever the section is called.

"Parts that must agree" pairs the objectives with the methodology, results, discussion, conclusion and abstract, but a section only
counts as the objectives when its heading says so ("Objectives", "Statement of the Problem", "Purpose"...). Many papers state the
general objective inside the introduction or the rationale instead ("This study aims to...", "The general objective of this study
is to..."), so their objectives were never compared with anything. This module finds that sentence in any kind of research paper
(quantitative, qualitative, developmental/capstone, experimental) and names the section that holds it, so that section can take the
objectives role and the AI review can be told what the objective is.
"""
import re
from typing import Any, Dict, List, Optional

# Strongest wording first: an explicit "general objective" beats "this study aims to", which beats a weaker phrasing.
_PATTERNS = [
    (3, re.compile(r"\b(?:general|main|primary|overall|principal|major|ultimate)\s+(?:research\s+)?(?:objective|aim|purpose|goal)s?\b", re.I)),
    (2, re.compile(r"\b(?:the\s+)?(?:purpose|aim|objective|goal)s?\s+of\s+(?:this|the\s+present|the|our)\s+"
                   r"(?:study|research|paper|project|thesis|capstone(?:\s+project)?|investigation|work)\s+(?:is|was|are|were)\b", re.I)),
    (2, re.compile(r"\b(?:this|the\s+present|our|the)\s+(?:study|research|paper|project|thesis|capstone(?:\s+project)?|investigation|work|system)\s+"
                   r"(?:primarily\s+|mainly\s+|generally\s+)?(?:aims?|aimed|seeks?|sought|intends?|intended|attempts?|attempted|endeavou?rs?|"
                   r"endeavou?red|wants?|wanted|is\s+designed|was\s+designed|was\s+conducted|is\s+conducted|was\s+undertaken|is\s+undertaken)\s+to\b", re.I)),
    (2, re.compile(r"\b(?:had|has|have)\s+(?:\w+\s+)?(?:main\s+|specific\s+|research\s+)?(?:objectives|aims|goals|research\s+questions)\b", re.I)),
    (2, re.compile(r"^\s*(?:general\s+|research\s+)?(?:objectives?|aims?|purpose)\s*:", re.I)),
    (2, re.compile(r"\b(?:the\s+)?(?:main\s+|central\s+|general\s+)?research\s+questions?\s+(?:was|were|is|are)\b", re.I)),
    (1, re.compile(r"\b(?:the\s+)?(?:main\s+)?hypothes[ie]s\s+(?:was|were|is|are)\b", re.I)),
    (2, re.compile(r"\bthe\s+(?:specific\s+)?(?:objectives|aims)\s+(?:of\s+(?:this|the)\s+\w+\s+)?(?:are|were)\b", re.I)),
    (1, re.compile(r"\b(?:this|the\s+present)\s+(?:study|research|paper|project|thesis)\s+(?:examined|examines|investigated|investigates|tested|tests|"
                   r"explored|explores|assessed|assesses|evaluated|evaluates|determined|determines|developed|develops|analy[sz]ed|analy[sz]es)\b", re.I)),
    (1, re.compile(r"\b(?:we|the\s+researchers?|the\s+proponents?|the\s+authors?)\s+(?:aim|aimed|seek|sought|intend|intended)\s+to\b", re.I)),
    (1, re.compile(r"\b(?:sought|seeks|aims|aimed)\s+to\s+(?:determine|assess|examine|evaluate|investigate|develop|design|identify|explore|"
                   r"analy[sz]e|measure|describe|compare|establish|create|build|implement)\b", re.I)),
]
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")   # not on ":", so "The research question was: Does ..." stays whole
# Where an objective is looked for when no section is headed as the objectives, best first. The abstract comes last: it is
# compared with the objectives, so it should not become them unless nothing else states the aim.
_ROLE_ORDER = {"objectives": 0, "introduction": 1, "body": 2, "literature": 3, "methodology": 4, "abstract": 5}
NO_OBJECTIVE_NOTE = ("No objective could be found in this paper, so the pairings that compare the objective with the abstract, methodology, "
                     "results, discussion and conclusion could not be evaluated, and no score is shown. State the objective and scan again.")


def objective_missing(objective, roles) -> bool:
    """True when the paper states no objective anywhere (no aim sentence found and no part with the objectives role). Such a paper has no
    objective pairings to fail, so its score would rise only because the objective is missing (found 2026-12-18)."""
    return not objective and "objectives" not in (roles or {}).values()


MISSING_MESSAGE = ("Scanning cannot proceed because the Research Objectives section could not be identified. "
                   "Please restore the section or verify that the uploaded document contains it.")
NOT_READ_MESSAGE = ("Scanning cannot proceed because Resync found wording about the research objectives in your document but could not "
                    "read it as a section. Put a heading such as \u201cObjectives of the Study\u201d on its own line, write the objectives "
                    "under it, and upload the document again.")
# A line that is a heading for the objectives, whatever the numbering: "Objectives of the Study", "Research Objectives",
# "Specific Objectives", "Aims and Objectives", "Statement of the Objectives", "Purpose of the Study".
_OBJECTIVES_HEADING = re.compile(
    r"^(?:(?:general|specific|main|research|study)\s+)?(?:objectives?|aims?)(?:\s+and\s+(?:objectives?|aims?|scope))?(?:\s+(?:of|for)\s+(?:the|this)\s+(?:study|research|paper|project))?$"
    r"|^(?:aims?\s+and\s+)?(?:objectives?|aims?)\s+(?:of|for)\s+(?:the|this)\s+(?:study|research|paper|project)$"
    r"|^statement\s+of\s+(?:the\s+)?(?:objectives?|purpose)$|^purpose\s+of\s+(?:the|this)\s+study$|^research\s+questions?$", re.I)


def has_objectives_heading(text: str) -> bool:
    """True when a line of the document is, by itself, a heading for the objectives (never a sentence that mentions them)."""
    for line in (text or "").splitlines():
        heading = re.sub(r"^(?:chapter\s+\w+\s*[:.\-\u2013\u2014]?\s*)?(?:\d+(?:\.\d+)*[.)]?|[ivxl]+[.)])?\s*", "", line.strip(), flags=re.I).strip(" :.-\u2013\u2014\t")
        if heading and len(heading.split()) <= 8 and not line.strip().endswith((".", "?", "!")) and _OBJECTIVES_HEADING.match(heading):
            return True
    return False


def refusal(raw_text: str) -> Dict[str, str]:
    """Why a paper with no objective cannot be scanned: the section is not there, or it is there and could not be read."""
    wording = has_objectives_heading(raw_text) or find_general_objective([{"name": "document", "text": raw_text or ""}]) is not None
    return {"kind": "not_read" if wording else "missing", "message": NOT_READ_MESSAGE if wording else MISSING_MESSAGE}


def scan_gate(objective, roles, raw_text: str, selection_active: bool) -> Optional[Dict[str, str]]:
    """None when the scan may go on, else {"kind", "message"}. The whole paper is compared with its objectives, so a paper that states none
    cannot be scored; a scan of sections the person chose does not need them."""
    if selection_active or not objective_missing(objective, roles):
        return None
    return refusal(raw_text)


ASSIGNABLE_ROLES = {"introduction", "body"}   # parts that may take the objectives role; any other role is kept
MIN_WORDS = 8   # shorter "sentences" are headings or fragments, never the objective


def _lines(text: str) -> List[str]:
    """The text's lines, with a sentence that a converted file broke over several lines put back together."""
    lines: List[str] = []
    for line in (part.strip() for part in (text or "").split("\n")):
        if not line:
            continue
        previous = lines[-1] if lines else ""
        wrapped = previous and previous[-1] not in ".!?:" and (line[0].islower() or previous.endswith("-") or len(previous) >= 60)
        if wrapped:
            lines[-1] = previous + ("" if previous.endswith("-") else " ") + line
        else:
            lines.append(line)
    return lines


def _sentences(text: str) -> List[str]:
    return [part.strip() for line in _lines(text) for part in _SENTENCE_RE.split(line) if part.strip()]


# A sentence that only points at the objectives ("The objectives are discussed in Chapter 1.") states none (2026-12-18).
_PASSING = re.compile(r"\b(?:discussed|described|presented|outlined|listed|stated|explained|detailed|covered|elaborated)\s+"
                      r"(?:in|under|below|above|later|earlier|further|elsewhere)\b", re.I)


def _strength(sentence: str) -> int:
    if _PASSING.search(sentence):
        return 0
    return max((weight for weight, pattern in _PATTERNS if pattern.search(sentence)), default=0)


def find_general_objective(sections: List[Dict[str, Any]], roles: Optional[Dict[str, str]] = None,
                           only_roles: Optional[set] = None) -> Optional[Dict[str, Any]]:
    """The sentence that states the paper's general objective and the section it is in, or None.

    Returns {"section", "index", "sentence", "strength", "from_heading"}. A section headed as the objectives wins when it states an
    aim; otherwise the strongest statement in the sections most likely to hold it (introduction first, abstract last)."""
    roles = roles or {}
    best = None
    for index, section in enumerate(sections):
        role = roles.get(section["name"]) or section.get("role") or "body"
        if role in ("results", "discussion", "conclusion", "recommendations", "references"):
            continue   # these report or reflect on the objective; they are what it is compared with
        if only_roles is not None and role not in only_roles:
            continue
        for position, sentence in enumerate(_sentences(section.get("text") or "")):
            strength = _strength(sentence)
            if not strength or len(sentence.split()) < MIN_WORDS:
                continue
            rank = (0 if role == "objectives" else 1, -strength, _ROLE_ORDER.get(role, 2), index, position)
            if best is None or rank < best[0]:
                best = (rank, {"section": section["name"], "index": index, "sentence": sentence, "strength": strength,
                               "from_heading": role == "objectives"})
    return best[1] if best else None


def with_objective_role(sections: List[Dict[str, Any]], roles: Dict[str, str]) -> Dict[str, Any]:
    """Roles where the section stating the general objective has the objectives role, plus what was found.

    Nothing changes when a section is already headed as the objectives. Otherwise the section holding the objective sentence takes
    the objectives role, so the pairing rules compare it with the methodology, results, discussion, conclusion and abstract."""
    found = find_general_objective(sections, roles)
    updated = dict(roles)
    has_heading = any(roles.get(section["name"]) == "objectives" for section in sections)
    if found and not has_heading and roles.get(found["section"]) != "abstract":
        # Only a part with no role of its own can become the objectives. A methodology, literature or ethics part that happens to
        # state the aim keeps its role: taking it away left the paper with no methodology to compare with the objectives
        # (audit 2026-12-18: three of ten real papers lost their methodology this way).
        holder = find_general_objective(sections, roles, only_roles=ASSIGNABLE_ROLES)
        if holder:
            updated[holder["section"]] = "objectives"
            found = {**found, "role_assigned": True, "role_section": holder["section"], "previous_role": roles.get(holder["section"]) or "body"}
    return {"roles": updated, "objective": found}
