"""Why each pair of sections is compared, what is checked between them, and exactly which text was compared.

The pairs themselves are chosen by fixed rules (see PAIRING_RULES): only the CROSS-SECTION pairs, the sections whose roles must
agree (CROSS_ROLE_PAIRS) wherever they sit in the paper. Two sections that merely follow each other are NOT compared (owner decision
2026-12-09, pairing-2026-12-09); a role pair that happens to sit next to each other still is, because the roles chose it. The PyTorch model only RATES the pairs; it does not choose them. spaCy only
splits text into sentences (for the windows below). Gemini reviews the pairs the model rated as weak, plus the key far-apart
pairs, and the pairs a user adds. Nothing here imports torch, so the API can explain a report without the ML worker.

Keep WORKER_CROSS_ROLE_PAIRS, WINDOW_WORDS and the window functions identical to services/v7_logic.py (the worker that rates
the pairs); tests/test_pairing_rules.py checks that they match. API_CROSS_ROLE_PAIRS are rules the worker does not know yet: the
API asks the worker to rate those pairs itself (main._rate_rule_pairs), so the deployed Modal worker does not need a redeploy.

Far-apart pairs are scored per ROLE PAIR (group_key): a paper split into many subsections has many methodology x results pairs,
and each of them counting as its own check would let one role pair outweigh the rest. The group counts once, at its lowest score.
"""

import math
import re
from functools import lru_cache
import os
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

RULES_VERSION = "pairing-2026-12-09.2"
WINDOW_WORDS = 170
MAX_USER_PAIRS = 10            # added pairs each cost one extra model rating, so a scan accepts at most this many

ROLE_LABELS = {
    "abstract": "Abstract", "introduction": "Introduction", "objectives": "Objectives", "literature": "Review of literature",
    "methodology": "Methodology", "results": "Results", "discussion": "Discussion", "conclusion": "Conclusion",
    "recommendations": "Recommendations", "references": "References", "body": "Other section",
}

# Far-apart roles that must agree, and what is checked between them.
CROSS_RELATIONSHIPS: Dict[frozenset, str] = {
    frozenset(("objectives", "methodology")): "The methods described can actually answer the stated objectives.",
    frozenset(("objectives", "results")): "The results report on each objective the paper set.",
    frozenset(("objectives", "discussion")): "The discussion interprets the results against the stated objectives.",
    frozenset(("objectives", "conclusion")): "The conclusion answers the objectives the paper set out.",
    frozenset(("methodology", "results")): "The results come from the methods described: the same design, participants, instruments and analysis.",
    frozenset(("methodology", "discussion")): "The discussion stays within what the methods can support.",
    frozenset(("methodology", "conclusion")): "The conclusions are supported by the methods that were used.",
    frozenset(("introduction", "conclusion")): "The conclusion answers the problem raised in the introduction.",
    frozenset(("abstract", "results")): "The abstract reports the same results as the results section.",
    frozenset(("abstract", "conclusion")): "The abstract's conclusion matches the paper's conclusion.",
    frozenset(("abstract", "methodology")): "The abstract describes the same methods as the methodology section.",
    frozenset(("abstract", "objectives")): "The abstract states the same aims as the objectives.",
    frozenset(("results", "conclusion")): "The conclusion only claims what the results show.",
    frozenset(("discussion", "conclusion")): "The conclusion agrees with how the discussion interpreted the results.",
}
CROSS_ROLE_PAIRS = set(CROSS_RELATIONSHIPS)
# The role pairs the model worker already pairs (same set as v7_logic.CROSS_ROLE_PAIRS); the API rates the others itself.
API_CROSS_ROLE_PAIRS = {frozenset(("results", "conclusion")), frozenset(("discussion", "conclusion"))}
WORKER_CROSS_ROLE_PAIRS = CROSS_ROLE_PAIRS - API_CROSS_ROLE_PAIRS

# ---------------------------------------------------------------- why each rule exists (provenance; changes no score)
# Every cross-section rule carries a "basis": "literature" (with SOURCES keys) or "design-decision" (the owner chose it and
# no opened source states it). "strength" says how directly the cited text supports the rule: "direct" (the source asks that very
# question), "indirect" (the source asks a nearby question and the rule is an extension of it) or None for a design decision.
# A citation is listed only for a source that was opened and read (checked 2026-12-09). Never add one from memory.
SOURCES: Dict[str, Dict[str, str]] = {
    "jbi_qualitative": {
        "citation": "JBI Critical Appraisal Checklist for Qualitative Research (Joanna Briggs Institute, University of Adelaide), 10 questions.",
        "url": "https://jbi.global/sites/default/files/2020-07/Checklist_for_Qualitative_Research.pdf",
        "checked": "2026-12-09 (opened, text read)"},
    "casp_qualitative": {
        "citation": "CASP Qualitative Research Checklist, 10 questions, 31.05.13 version (Critical Appraisal Skills Programme), CC BY-NC-SA 3.0.",
        "url": "https://blogs.ubc.ca/ghr3ginakhalaf/files/2018/01/CASP.pdf (a copy hosted at UBC; www.casp-uk.net is the publisher)",
        "checked": "2026-12-09 (opened, text read; the copy, not casp-uk.net)"},
    "morse_2002": {
        "citation": "Morse, J. M., Barrett, M., Mayan, M., Olson, K., & Spiers, J. (2002). Verification strategies for establishing reliability and "
                    "validity in qualitative research. International Journal of Qualitative Methods, 1(2).",
        "url": "https://sites.ualberta.ca/~iiqm/backissues/1_2final/pdf/morseetal.pdf",
        "checked": "2026-12-09 (opened, text read)"},
    "maxwell_loomis_2002": {
        "citation": "Maxwell, J. A., & Loomis, D. M. (2002). Mixed methods design: an alternative approach (chapter with the interactive model of "
                    "design). The book details were not on the pages read, so they are not given here.",
        "url": "https://study.sagepub.com/sites/default/files/Maxwell%20and%20Loomis%202002.pdf",
        "checked": "2026-12-09 (opened, text read; bibliographic details unverified)"},
}

DESIGN_DECISION = {"basis": "design-decision", "sources": [], "strength": None}


def _lit(sources: List[str], strength: str, note: str) -> Dict[str, Any]:
    return {"basis": "literature", "sources": sources, "strength": strength, "note": note}


def _design(note: str) -> Dict[str, Any]:
    return {**DESIGN_DECISION, "note": note}


CROSS_BASIS: Dict[frozenset, Dict[str, Any]] = {
    frozenset(("objectives", "methodology")): _lit(
        ["jbi_qualitative", "casp_qualitative", "morse_2002", "maxwell_loomis_2002"], "direct",
        "JBI Q2 asks for congruity between the research methodology and the research question or objectives; CASP Q3 asks whether the "
        "design was appropriate to the aims; Morse et al. list methodological coherence as a verification strategy; Maxwell and Loomis "
        "present research questions and methods as interacting parts of one design."),
    frozenset(("methodology", "results")): _lit(
        ["jbi_qualitative"], "direct",
        "JBI Q4 asks for congruity between the research methodology and the representation and analysis of data."),
    frozenset(("methodology", "discussion")): _lit(
        ["jbi_qualitative"], "direct",
        "JBI Q5 asks for congruity between the research methodology and the interpretation of results."),
    frozenset(("methodology", "conclusion")): _lit(
        ["jbi_qualitative"], "indirect",
        "JBI Q5 (methodology and interpretation of results) and Q10 (conclusions flow from the analysis); extending both to the "
        "conclusion section is Resync's own step."),
    frozenset(("objectives", "discussion")): _lit(
        ["casp_qualitative"], "indirect",
        "CASP Q9 asks whether the findings are discussed in relation to the original research question; applying it to the "
        "discussion section is Resync's own step."),
    frozenset(("objectives", "results")): _lit(
        ["casp_qualitative"], "indirect",
        "CASP Q9 (findings related to the original research question); applying it to the results section is Resync's own step."),
    frozenset(("objectives", "conclusion")): _lit(
        ["casp_qualitative"], "indirect",
        "CASP Q9 (findings related to the original research question); the conclusion answering the objectives is Resync's extension."),
    frozenset(("results", "conclusion")): _lit(
        ["jbi_qualitative"], "direct",
        "JBI Q10 asks whether the conclusions drawn flow from the analysis, or interpretation, of the data."),
    frozenset(("discussion", "conclusion")): _lit(
        ["jbi_qualitative"], "direct",
        "JBI Q10: the conclusions flow from the analysis, or interpretation, of the data."),
    frozenset(("introduction", "conclusion")): _design(
        "No opened source states this pair. The conclusion answering the problem raised in the introduction is a design decision."),
    frozenset(("abstract", "results")): _design(
        "No opened source states this pair. Abstract consistency with the paper is a design decision; no journal-review guide was opened."),
    frozenset(("abstract", "conclusion")): _design(
        "No opened source states this pair. Weakest basis: a design decision, no journal-review guide was opened."),
    frozenset(("abstract", "methodology")): _design(
        "No opened source states this pair. Weakest basis: a design decision, no journal-review guide was opened."),
    frozenset(("abstract", "objectives")): _design(
        "No opened source states this pair. Weakest basis: a design decision, no journal-review guide was opened."),
}

def basis_for(role_a: str, role_b: str) -> Dict[str, Any]:
    """The provenance of the rule behind a pair of roles."""
    return CROSS_BASIS.get(frozenset((role_a, role_b)), _design("Not one of the 14 fixed role pairs: compared because every section is paired with every other section. No published study states this pair."))


def provenance_report() -> Dict[str, Any]:
    """Every rule with its basis, for the pairing object of a report and for docs/PAIRING.md."""
    return {
        "sources": SOURCES,
        "cross_section": [{"roles": sorted(pair), **CROSS_BASIS[pair]} for pair in sorted(CROSS_BASIS, key=lambda item: sorted(item))],
        "validation_note": ("No study validates this exact set of pairs or the combined score; validation against human ratings is pending "
                            "(docs/METHOD_BASIS.md)."),
    }


PAIRING_RULES = {
    "rules_version": RULES_VERSION,
    "chosen_by": "fixed rules (not by the model, not by spaCy)",
    "cross_section_rule": "Two sections are compared only when their roles must agree (for example objectives and conclusion), wherever they sit in the paper, even right next to each other. Sections that merely follow each other are not compared.",
    "cross_section_grouping": ("Far-apart pairs are scored per role pair. When a paper has several sections with the same role (for example "
                               "three methodology subsections and two results subsections), all their pairs form one group that counts as ONE "
                               "check, scored at the lowest score in the group, so subsections do not inflate the number of checks."),
    "cross_section_pairs": [{"roles": sorted(pair), "checks": text, "basis": CROSS_BASIS[pair]["basis"], "sources": CROSS_BASIS[pair]["sources"]}
                            for pair, text in sorted(CROSS_RELATIONSHIPS.items(), key=lambda item: sorted(item[0]))],
    "provenance": provenance_report(),
    "no_roles_rule": "Every section is paired with every other section, with or without a recognised role; the fixed role pairs are looked at first.",
    "user_rule": "You can add up to {} pairs of your own and remove any pair before scanning; changed pairs are marked.".format(MAX_USER_PAIRS),
    "compared_text": "The model reads about {} words of each section: the START of both sections.".format(WINDOW_WORDS),
    "roles": "A section's role comes from its heading, matched against the known academic headings (Introduction, Methodology, ...).",
    "model": "The PyTorch model rates every compared pair from 0 to 1 in four categories. It does not choose the pairs.",
    "spacy": "spaCy only splits text into sentences, so the compared text starts and ends on a sentence.",
    "ai_review": "The AI (Gemini) reviews every pair the model rated below 0.95, the key far-apart pairs, and every pair you added.",
}


# ---------------------------------------------------------------- the text the model compares (same as v7_logic)
@lru_cache(maxsize=1)
def _nlp():
    import spacy
    nlp = spacy.blank("en")
    nlp.add_pipe("sentencizer")
    return nlp


def _sentences(text: str) -> List[str]:
    return [s.text.strip() for s in _nlp()(text or "").sents if s.text.strip()]


def head_window(text: str, limit: int = WINDOW_WORDS) -> str:
    taken, count = [], 0
    for sentence in _sentences(text):
        words = len(sentence.split())
        if taken and count + words > limit:
            break
        taken.append(sentence)
        count += words
        if count >= limit:
            break
    return " ".join(taken)


def tail_window(text: str, limit: int = WINDOW_WORDS) -> str:
    taken, count = [], 0
    for sentence in reversed(_sentences(text)):
        words = len(sentence.split())
        if taken and count + words > limit:
            break
        taken.insert(0, sentence)
        count += words
        if count >= limit:
            break
    words = " ".join(taken).split()
    return " ".join(words[-limit:]) if len(words) > limit else " ".join(taken)


# ---- Profile skim_v1 (OFF by default): windows of every section instead of the start of each section only.
# This block is IDENTICAL in services/pairing.py and services/v7_logic.py (tests/test_skim.py checks the two copies match).
# Every number is an UNTUNED placeholder - needs labelled data. None was set from a fixture.
SKIM_WINDOW_WORDS = int(os.getenv("SKIM_WINDOW_WORDS", "170"))    # UNTUNED. Capped by skim_window_words() so a window fits the model's 256 tokens
SKIM_STEP_WORDS = int(os.getenv("SKIM_STEP_WORDS", "85"))         # UNTUNED
SKIM_M = int(os.getenv("SKIM_M", "3"))                            # UNTUNED: lowest-matching window pairs scored per pair of sections
SKIM_PERCENTILE = float(os.getenv("SKIM_PERCENTILE", "10"))       # UNTUNED
# Weakest link: the pair score is a low percentile of its window scores. "original" keeps only the original 170-word pair's scores.
# Design choice, no source, pending expert validation.
SKIM_AGGREGATION = os.getenv("SKIM_AGGREGATION", "percentile")
SKIM_MAX_WINDOWS = int(os.getenv("SKIM_MAX_WINDOWS", "400"))      # UNTUNED: hard cap on windows per scan; over it the step is widened and coverage reported
SKIM_TOKENS_PER_WORD = 1.5   # design choice, untuned: a safe words-to-tokens estimate, so a window never needs more than the model's 256 tokens


def skim_enabled() -> bool:
    return "skim_v1" in [name.strip() for name in os.getenv("SCORING_PROFILES", "").split(",")]


def skim_window_words(max_tokens: int = 256) -> int:
    return max(1, min(SKIM_WINDOW_WORDS, int(max_tokens / SKIM_TOKENS_PER_WORD)))


def window_count(length: int, window: int, step: int) -> int:
    """N = ceil((L - w) / s) + 1 windows for a section of L words; a section of w words or fewer is one window (none when empty)."""
    if length <= 0:
        return 0
    if length <= window:
        return 1
    return math.ceil((length - window) / step) + 1


def window_ranges(length: int, window: int, step: int) -> list:
    """[(start, end)] word ranges of the windows. The last one is moved back so it ends at the section's end and is full size."""
    count = window_count(length, window, step)
    if count == 0:
        return []
    if length <= window:
        return [(0, length)]
    starts = []
    for k in range(count):
        start = min(k * step, length - window)
        if not starts or start != starts[-1]:
            starts.append(start)
    return [(start, start + window) for start in starts]


def plan_step(lengths: list, window: int, step: int, cap: Optional[int]) -> tuple:
    """(step used, widened, over_cap): the smallest step at or above `step` for which all sections together need at most `cap`
    windows. Widening the step (past the window size it leaves gaps) lowers coverage, which the caller reports. over_cap is True
    when even the widest step cannot fit the cap (every long section keeps a start and an end window)."""
    def total(s: int) -> int:
        return sum(window_count(n, window, s) for n in lengths)
    if cap is None or total(step) <= cap:
        return step, False, False
    widest = max(max(lengths, default=0), step)
    if total(widest) > cap:
        return widest, True, True
    low, high = step, widest
    while low < high:
        middle = (low + high) // 2
        if total(middle) <= cap:
            high = middle
        else:
            low = middle + 1
    return low, True, False


def coverage(lengths: list, scored_ranges: list) -> float:
    """Words covered by at least one scored window / total words. scored_ranges[i] is the list of (start, end) ranges scored in section i."""
    total = sum(lengths)
    if total <= 0:
        return 0.0
    covered = 0
    for ranges in scored_ranges:
        end_of_last = -1
        for start, end in sorted(ranges):
            start = max(start, end_of_last)
            if end > start:
                covered += end - start
                end_of_last = end
    return covered / total


def percentile(values: list, q: float) -> float:
    """The q-th percentile (0 to 100) by linear interpolation: the weakest-link score of a pair's window scores."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * min(max(q, 0.0), 100.0) / 100.0
    low = int(math.floor(position))
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def locate(section_text: str, window: str) -> Dict[str, Optional[int]]:
    """Where a compared window sits in its section: paragraph numbers (1-based) and character offsets in the section text."""
    text = section_text or ""
    words = window.split()
    if not words:
        return {"paragraph_start": None, "paragraph_end": None, "char_start": None, "char_end": None}
    pattern = r"\s+".join(re.escape(word) for word in words)
    match = re.search(pattern, text)
    if not match:   # the window lost its line breaks or a long sentence was cut: fall back to its first and last few words
        head = re.search(r"\s+".join(re.escape(word) for word in words[:6]), text)
        tail = None
        for tail in re.finditer(r"\s+".join(re.escape(word) for word in words[-6:]), text):
            pass
        if not head or not tail:
            return {"paragraph_start": None, "paragraph_end": None, "char_start": None, "char_end": None}
        start, end = head.start(), tail.end()
    else:
        start, end = match.start(), match.end()
    return {"paragraph_start": text[:start].count("\n") + 1, "paragraph_end": text[:end].count("\n") + 1,
            "char_start": start, "char_end": end}


# ---------------------------------------------------------------- why a pair exists and what it checks
def _role(sections: List[Dict[str, Any]], roles: Dict[str, str], index: int) -> str:
    return (roles or {}).get(sections[index]["name"]) or sections[index].get("role") or "body"


def describe_pair(sections: List[Dict[str, Any]], roles: Dict[str, str], index_a: int, index_b: int,
                  any_roles: bool, user_added: bool = False, whole_paper: bool = False) -> Dict[str, Any]:
    role_a, role_b = _role(sections, roles, index_a), _role(sections, roles, index_b)
    name_a, name_b = sections[index_a]["name"], sections[index_b]["name"]
    if whole_paper:
        kind = "whole_paper"
        reason = (f'Added because the check that reads the whole paper found statements in "{name_a}" and "{name_b}" '
                  "that disagree, even though the pairing rules did not compare these two sections.")
        checks = "The statements quoted from the two sections must not contradict each other."
    elif user_added:
        kind = "user"
        reason = f'You added this pair, so "{name_a}" and "{name_b}" are compared although the pairing rules would not compare them.'
        checks = CROSS_RELATIONSHIPS.get(frozenset((role_a, role_b))) or "The two sections must agree on aims, methods, claims and figures."
    elif not any_roles:
        kind = "cross_section"
        reason = "Every section is paired with every other section, and no section role was recognised in this paper."
        checks = "The two sections must agree on aims, methods, claims and figures."
    else:
        kind = "cross_section"
        if frozenset((role_a, role_b)) in CROSS_RELATIONSHIPS:
            reason = (f'"{name_a}" is the {ROLE_LABELS.get(role_a, role_a).lower()} and "{name_b}" is the '
                      f'{ROLE_LABELS.get(role_b, role_b).lower()}. These must agree wherever they sit in the paper.')
        else:
            reason = f'Every section is paired with every other section, so "{name_a}" and "{name_b}" are compared.'
        checks = CROSS_RELATIONSHIPS.get(frozenset((role_a, role_b))) or "The two sections must agree on aims, methods, claims and figures."
    out = {"pair_type": kind, "pair_reason": reason, "relationship_checked": checks,
           "roles": {"section_a": role_a, "section_b": role_b}}
    if kind == "cross_section":
        basis = basis_for(role_a, role_b)
        out["rule_basis"] = {"basis": basis["basis"], "strength": basis["strength"], "sources": basis["sources"], "note": basis["note"]}
    return out


def compared_passages(sections: List[Dict[str, Any]], index_a: int, index_b: int) -> Dict[str, Any]:
    """The exact text the model rated for this pair, with where it sits in each section."""
    text_a, text_b = sections[index_a]["text"] or "", sections[index_b]["text"] or ""
    window_a = head_window(text_a)   # every pair is compared on the start of both sections (no pair is judged as a transition any more)
    window_b = head_window(text_b)
    return {
        "section_a": {"section": sections[index_a]["name"], "part": "start", "text": window_a,
                      **locate(text_a, window_a)},
        "section_b": {"section": sections[index_b]["name"], "part": "start", "text": window_b, **locate(text_b, window_b)},
    }


def ai_review_reason(pair: Dict[str, Any], always_reviewed: Set[int], threshold: float) -> Dict[str, Any]:
    """Whether the AI (Gemini) reviewed this pair, and why or why not."""
    rating = pair["scores"].get("overall_coherence")
    if pair.get("found_by_full_check"):
        return {"reviewed": True, "reason": "Found by the check that reads the whole paper; a second AI review confirmed the disagreement."}
    from services import scoring_profiles
    if scoring_profiles.enabled("proof_v1") and not pair.get("user_included"):   # pairs are chosen by rule, never by rating
        if pair.get("explanation") is not None:
            return {"reviewed": True, "reason": "The pairing rules chose this pair for review."}
        if pair.get("not_selected"):
            return {"reviewed": False, "reason": "Not sent to the AI: it was not among the pairs the rules chose for review."}
        return {"reviewed": False, "reason": "The pairing rules chose this pair, but the AI review did not finish."}
    if pair.get("user_included"):
        why = "You added this pair, so the AI always reviews it"
    elif id(pair) in always_reviewed:
        why = "This is a key far-apart pair (such as objectives and conclusion), so the AI always reviews it"
    elif rating is not None and rating < threshold:
        why = f"The model rated it {rating:.2f}, below {threshold}, so the AI reviews it"
    elif rating is not None:
        return {"reviewed": False, "reason": f"Not sent to the AI: the model rated it {rating:.2f} ({threshold} or more), which counts as consistent."}
    else:
        return {"reviewed": False, "reason": "Not rated: one of the sections had too little text."}
    if pair.get("explanation") is None:
        return {"reviewed": False, "reason": why + ", but the AI review did not finish. Its result rests on the model's rating alone."}
    return {"reviewed": True, "reason": why + "."}


# ---------------------------------------------------------------- what the user chose
def _key(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r" \(\d+\)$", "", (name or "").strip().lower()))


def resolve_overrides(overrides: Optional[Dict[str, Any]], sections: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Turns {"include": [[a, b]], "exclude": [[a, b]]} (section names) into index pairs, with a note for every entry that
    could not be used."""
    by_name = {_key(section["name"]): index for index, section in enumerate(sections)}
    for index, section in enumerate(sections):
        if section.get("display_name"):
            by_name.setdefault(_key(section["display_name"]), index)
    result = {"include": set(), "exclude": set(), "notes": []}
    for action in ("include", "exclude"):
        for entry in (overrides or {}).get(action) or []:
            if not isinstance(entry, (list, tuple)) or len(entry) != 2:
                result["notes"].append(f"Ignored a {action} entry that is not a pair of two section names.")
                continue
            first, second = by_name.get(_key(str(entry[0]))), by_name.get(_key(str(entry[1])))
            if first is None or second is None:
                missing = entry[0] if first is None else entry[1]
                result["notes"].append(f'Ignored "{entry[0]}" and "{entry[1]}": no section called "{missing}" was found in the paper.')
                continue
            if first == second:
                result["notes"].append(f'Ignored "{entry[0]}" paired with itself.')
                continue
            result[action].add((min(first, second), max(first, second)))
    both = result["include"] & result["exclude"]
    if both:
        result["include"] -= both
        result["notes"].append("A pair was both added and removed; it was removed.")
    if len(result["include"]) > MAX_USER_PAIRS:
        kept = sorted(result["include"])[:MAX_USER_PAIRS]
        result["notes"].append(f"Only the first {MAX_USER_PAIRS} added pairs were used.")
        result["include"] = set(kept)
    return result


def default_pair(index_a: int, index_b: int, sections: List[Dict[str, Any]], roles: Dict[str, str], any_roles: bool) -> bool:
    """Would the pairing rules compare these two sections without any user choice? Yes, every two sections are paired with each other
    (owner decision 2026-12-09, second part): no pair is skipped because of its roles or because the sections sit next to each other.
    Only the sections left out before pairing (comparable_sections_report) never form a pair."""
    return index_a != index_b


# A paper with many sections has very many pairs (22 sections = 231). Above this number only the important pairs are compared: the pairs with
# the fixed role pairs that a published checklist asks for (CROSS_BASIS basis "literature": JBI, CASP, Morse, Maxwell and Loomis).
ALL_PAIRS_LIMIT = int(os.getenv("ALL_PAIRS_LIMIT", "60"))


# Profile proof_v1: the parts that are never left out of a long paper, and the parts of the study each is compared with.
FRONT_ROLES = ("abstract", "introduction", "literature", "objectives")
ANCHOR_ROLES = ("objectives", "methodology", "results", "conclusion")


def front_pairs(sections: List[Dict[str, Any]], roles: Dict[str, str]) -> List[Tuple[int, int]]:
    """Every abstract, introduction, literature and objectives section paired with the main section of each part of the study (the
    longest of its role, and any headed exactly by the role's name). Which sections count as main is a design choice."""
    role = [_role(sections, roles, i) for i in range(len(sections))]
    anchors = set()
    for kind in ANCHOR_ROLES:
        mine = [i for i, r in enumerate(role) if r == kind]
        if mine:
            anchors.add(max(mine, key=lambda i: len(sections[i].get("text") or "")))
            anchors.update(i for i in mine if sections[i]["name"].strip().lower() == kind)
    # the literature is compared with every methodology section: a tool or model it names must be the one the study used
    methods = {i for i, r in enumerate(role) if r == "methodology"}
    return sorted({(min(i, a), max(i, a)) for i, r in enumerate(role) if r in FRONT_ROLES
                   for a in (anchors | methods if r == "literature" else anchors) if i != a})


def _left_out_pairs(sections: List[Dict[str, Any]], roles: Dict[str, str], pairs: Set[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Owner decision 2026-12-13: every section is reviewed. One that is on no pair is paired with the main objectives and
    methodology sections (the longest of each). Screen-step lists state no claim and stay out."""
    from services import evidence
    role = [_role(sections, roles, i) for i in range(len(sections))]
    length = lambda i: len(sections[i].get("text") or "")
    anchors = [max(mine, key=length) for kind in ("objectives", "methodology") if (mine := [i for i, r in enumerate(role) if r == kind])]
    paired = {index for pair in pairs for index in pair}
    return [(min(i, a), max(i, a)) for i in range(len(sections))
            if i not in paired and length(i) and not evidence.is_walkthrough(sections[i].get("text", "")) for a in anchors if a != i]


def rule_pairs(sections: List[Dict[str, Any]], roles: Dict[str, str]) -> List[Tuple[int, int]]:
    """Every pair the rules compare: every section with every other section, as cross-section pairs (the sections the person chose, or
    every comparable section). When that is more than ALL_PAIRS_LIMIT pairs, only the important pairs are kept (the fixed role pairs with a
    literature basis, which includes the objective pairs with Methodology, Results, Discussion and Conclusion); a paper with no recognised role keeps every pair, because nothing can be called important."""
    any_roles = has_roles(sections, roles)
    every = [(i, j) for i in range(len(sections)) for j in range(i + 1, len(sections)) if default_pair(i, j, sections, roles, any_roles)]
    from services import scoring_profiles
    if scoring_profiles.enabled("evidence_v1"):   # candidate profile, OFF by default: only pairs with a source or a written reason
        from services import evidence
        every = evidence.justified_pairs(every, sections, roles)
    front = front_pairs(sections, roles) if scoring_profiles.enabled("proof_v1") else []   # candidate profile, OFF by default
    if scoring_profiles.enabled("proof_v1"):
        front = sorted(set(front) | set(_left_out_pairs(sections, roles, set(every) | set(front))))
    if len(every) <= ALL_PAIRS_LIMIT:
        return sorted(set(every) | set(front))
    important = [(i, j) for i, j in every
                 if basis_for(_role(sections, roles, i), _role(sections, roles, j))["basis"] == "literature"]
    return sorted(set(important) | set(front)) if important else every


def rule_pairs_to_rate(sections: List[Dict[str, Any]], roles: Dict[str, str], have: Set[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """The pairs the rules require that were not rated yet (the API rates them itself, so the deployed worker needs no redeploy)."""
    return [pair for pair in rule_pairs(sections, roles) if pair not in have]


def pairable_sections(sections: List[Dict[str, Any]], roles: Dict[str, str]) -> int:
    """How many sections belong to at least one pair the rules compare."""
    return len({index for pair in rule_pairs(sections, roles) for index in pair})


# How much a pair matters, for the order it is looked at and shown: 0 = it involves the objective (the pair that matters most),
# 1 = two sections whose roles must agree (the fixed role pairs), 2 = every other pair.
IMPORTANCE_AFTER_OBJECTIVES = ("methodology", "results", "discussion", "conclusion", "introduction", "abstract", "literature")


def importance_rank(role_a: Optional[str], role_b: Optional[str]) -> Tuple[int, int]:
    roles = {role_a, role_b}
    if "objectives" in roles:
        other = (roles - {"objectives"} or {"objectives"}).pop()
        return (0, IMPORTANCE_AFTER_OBJECTIVES.index(other) if other in IMPORTANCE_AFTER_OBJECTIVES else len(IMPORTANCE_AFTER_OBJECTIVES))
    if frozenset((role_a, role_b)) in CROSS_ROLE_PAIRS:
        return (1, 0)
    return (2, 0)


def group_key(pair: Dict[str, Any]) -> Tuple:
    """The check a far-apart pair belongs to: its two roles when both are known, otherwise the pair itself."""
    roles = pair.get("roles") or {}
    role_a, role_b = roles.get("section_a"), roles.get("section_b")
    if role_a and role_b and "body" not in (role_a, role_b) and role_a != role_b:
        return ("roles",) + tuple(sorted((role_a, role_b)))
    if pair.get("index_a") is not None and pair.get("index_b") is not None:
        return ("pair", pair["index_a"], pair["index_b"])
    return ("pair", pair.get("order") if pair.get("order") is not None else id(pair))


def group_label(key: Tuple) -> str:
    if key and key[0] == "roles":
        return f"{ROLE_LABELS.get(key[1], key[1])} vs {ROLE_LABELS.get(key[2], key[2])}"
    return "one pair"


def has_roles(sections: List[Dict[str, Any]], roles: Dict[str, str]) -> bool:
    return any(_role(sections, roles, index) != "body" for index in range(len(sections)))


def user_added_pairs(overrides: Dict[str, Any], sections: List[Dict[str, Any]], roles: Dict[str, str]) -> Set[Tuple[int, int]]:
    """The pairs the user added that the rules would not have compared anyway."""
    any_roles = has_roles(sections, roles)
    return {(i, j) for i, j in overrides.get("include", set()) if not default_pair(i, j, sections, roles, any_roles)}


def annotate_flow(flow: List[Dict[str, Any]], sections: List[Dict[str, Any]], roles: Dict[str, str],
                  always_reviewed: Iterable[Dict[str, Any]], threshold: float) -> None:
    """Adds to every pair why it exists, what it checks, the text compared and why the AI did or did not review it."""
    any_roles = any(_role(sections, roles, index) != "body" for index in range(len(sections)))
    always = {id(pair) for pair in always_reviewed}
    for pair in flow:
        i, j = pair["index_a"], pair["index_b"]
        pair.update(describe_pair(sections, roles, i, j, any_roles, user_added=bool(pair.get("user_included")),
                                  whole_paper=bool(pair.get("found_by_full_check"))))
        pair["pair_id"] = f"P{pair['order']}"
        pair["compared_passages"] = compared_passages(sections, i, j)
        pair["ai_review"] = ai_review_reason(pair, always, threshold)
        pair["user_modified"] = "included" if pair.get("user_included") else None


def _held_reason(sections, roles, i, j):
    from services import scoring_profiles
    if not scoring_profiles.enabled("evidence_v1"):   # candidate profile, OFF by default
        return None
    from services import evidence
    return evidence.why_not_compared(sections[i], sections[j], _role(sections, roles, i), _role(sections, roles, j))


def pairing_summary(flow: List[Dict[str, Any]], sections: List[Dict[str, Any]], roles: Dict[str, str],
                    excluded_sections: List[Dict[str, str]], overrides: Dict[str, Any]) -> Dict[str, Any]:
    """The rules used, every section left out and why, and every possible pair that was not compared and why."""
    any_roles = any(_role(sections, roles, index) != "body" for index in range(len(sections)))
    compared = {(pair["index_a"], pair["index_b"]) for pair in flow}
    not_compared = []
    for i in range(len(sections)):
        for j in range(i + 1, len(sections)):
            if (i, j) in compared:
                continue
            if (i, j) in overrides.get("exclude", set()):
                reason = "You removed this pair."
            elif len((sections[i]["text"] or "").split()) < 5 or len((sections[j]["text"] or "").split()) < 5:
                reason = "One of the sections has too little text to compare."
            elif (held := _held_reason(sections, roles, i, j)):
                reason = held
            elif not default_pair(i, j, sections, roles, any_roles):
                role_a, role_b = _role(sections, roles, i), _role(sections, roles, j)
                reason = ("They follow each other and no section role was recognised, so they are not compared." if not any_roles else
                          f"Their roles ({ROLE_LABELS.get(role_a, role_a)} and {ROLE_LABELS.get(role_b, role_b)}) are not roles that must agree.")
            else:
                reason = (f"This paper has more than {ALL_PAIRS_LIMIT} pairs, so only the important ones (the pairs a published checklist asks for) "
                          "are compared." if len(sections) * (len(sections) - 1) // 2 > ALL_PAIRS_LIMIT else "Left out of this report.")
            not_compared.append({"section_a": sections[i]["name"], "section_b": sections[j]["name"], "reason": reason})
    return {
        **PAIRING_RULES,
        "sections_compared": [{"name": section["name"], "role": _role(sections, roles, index)} for index, section in enumerate(sections)],
        "excluded_sections": excluded_sections,
        "pairs_compared": len(flow),
        "pairs_by_type": {kind: sum(1 for pair in flow if pair.get("pair_type") == kind)
                          for kind in ("cross_section", "user", "whole_paper")},
        "pairs_not_compared": not_compared,
        "user_changes": {"added": [[sections[i]["name"], sections[j]["name"]] for i, j in sorted(overrides.get("include", set()))],
                         "removed": [[sections[i]["name"], sections[j]["name"]] for i, j in sorted(overrides.get("exclude", set()))],
                         "notes": overrides.get("notes", []),
                         "warnings": []},
    }
