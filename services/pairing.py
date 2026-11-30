"""Why each pair of sections is compared, what is checked between them, and exactly which text was compared.

The pairs themselves are chosen by fixed rules (see PAIRING_RULES): every two neighbouring sections, and the far-apart
sections whose roles must agree (CROSS_ROLE_PAIRS). The PyTorch model only RATES the pairs; it does not choose them. spaCy only
splits text into sentences (for the windows below). Gemini reviews the pairs the model rated as weak, plus the key far-apart
pairs, and the pairs a user adds. Nothing here imports torch, so the API can explain a report without the ML worker.

Keep WORKER_CROSS_ROLE_PAIRS, WINDOW_WORDS and the window functions identical to services/v7_logic.py (the worker that rates
the pairs); tests/test_pairing_rules.py checks that they match. API_CROSS_ROLE_PAIRS are rules the worker does not know yet: the
API asks the worker to rate those pairs itself (main._rate_rule_pairs), so the deployed Modal worker does not need a redeploy.

Far-apart pairs are scored per ROLE PAIR (group_key): a paper split into many subsections has many methodology x results pairs,
and each of them counting as its own check would let one role pair outweigh the rest. The group counts once, at its lowest score.
"""

import re
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

RULES_VERSION = "pairing-2026-11-28.2"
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

# What a transition between two neighbouring sections should do, for the role pairs where it can be said more precisely.
NEIGHBOUR_RELATIONSHIPS: Dict[Tuple[str, str], str] = {
    ("abstract", "introduction"): "The introduction opens the study the abstract summarised.",
    ("introduction", "objectives"): "The objectives follow from the problem the introduction describes.",
    ("introduction", "literature"): "The literature review builds on the problem the introduction raises.",
    ("literature", "methodology"): "The methodology follows from the gaps and theories in the literature review.",
    ("objectives", "methodology"): "The methodology sets out how the objectives will be met.",
    ("methodology", "results"): "The results follow from the methods just described.",
    ("results", "discussion"): "The discussion interprets the results just reported.",
    ("discussion", "conclusion"): "The conclusion follows from the discussion.",
    ("results", "conclusion"): "The conclusion follows from the results just reported.",
}
GENERIC_NEIGHBOUR = "The second section continues from where the first one ends, without a gap or contradiction in aims, methods, claims or figures."

PAIRING_RULES = {
    "rules_version": RULES_VERSION,
    "chosen_by": "fixed rules (not by the model, not by spaCy)",
    "neighbour_rule": "Every two sections that follow each other in the paper are compared, because the text should flow from one to the next.",
    "cross_section_rule": "Two sections that are far apart are compared only when their roles must agree (for example objectives and conclusion).",
    "cross_section_grouping": ("Far-apart pairs are scored per role pair. When a paper has several sections with the same role (for example "
                               "three methodology subsections and two results subsections), all their pairs form one group that counts as ONE "
                               "check, scored at the lowest score in the group, so subsections do not inflate the number of checks."),
    "cross_section_pairs": [{"roles": sorted(pair), "checks": text} for pair, text in sorted(CROSS_RELATIONSHIPS.items(), key=lambda item: sorted(item[0]))],
    "no_roles_rule": "When no section role is recognised, every pair of sections is compared.",
    "user_rule": "You can add up to {} pairs of your own and remove any pair before scanning; changed pairs are marked.".format(MAX_USER_PAIRS),
    "compared_text": "The model reads about {} words of each section: the END of the first and the START of the second for neighbours, the START of both for far-apart pairs.".format(WINDOW_WORDS),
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
    neighbours = index_b == index_a + 1
    if whole_paper:
        kind = "whole_paper"
        reason = (f'Added because the check that reads the whole paper found statements in "{name_a}" and "{name_b}" '
                  "that disagree, even though the pairing rules did not compare these two sections.")
        checks = "The statements quoted from the two sections must not contradict each other."
    elif user_added:
        kind = "user"
        reason = f'You added this pair, so "{name_a}" and "{name_b}" are compared although the pairing rules would not compare them.'
        checks = CROSS_RELATIONSHIPS.get(frozenset((role_a, role_b))) or "The two sections must agree on aims, methods, claims and figures."
    elif neighbours:
        kind = "neighbour"
        reason = f'"{name_b}" comes right after "{name_a}" in the paper, so the text should flow from one to the other.'
        checks = NEIGHBOUR_RELATIONSHIPS.get((role_a, role_b)) or GENERIC_NEIGHBOUR
    elif not any_roles:
        kind = "cross_section"
        reason = "No section role was recognised in this paper, so every pair of sections is compared."
        checks = "The two sections must agree on aims, methods, claims and figures."
    else:
        kind = "cross_section"
        reason = (f'"{name_a}" is the {ROLE_LABELS.get(role_a, role_a).lower()} and "{name_b}" is the '
                  f'{ROLE_LABELS.get(role_b, role_b).lower()}. These must agree however far apart they are in the paper.')
        checks = CROSS_RELATIONSHIPS.get(frozenset((role_a, role_b))) or "The two sections must agree on aims, methods, claims and figures."
    return {"pair_type": kind, "pair_reason": reason, "relationship_checked": checks,
            "roles": {"section_a": role_a, "section_b": role_b}}


def compared_passages(sections: List[Dict[str, Any]], index_a: int, index_b: int) -> Dict[str, Any]:
    """The exact text the model rated for this pair, with where it sits in each section."""
    text_a, text_b = sections[index_a]["text"] or "", sections[index_b]["text"] or ""
    neighbours = index_b == index_a + 1
    window_a = tail_window(text_a) if neighbours else head_window(text_a)
    window_b = head_window(text_b)
    return {
        "section_a": {"section": sections[index_a]["name"], "part": "end" if neighbours else "start", "text": window_a,
                      **locate(text_a, window_a)},
        "section_b": {"section": sections[index_b]["name"], "part": "start", "text": window_b, **locate(text_b, window_b)},
    }


def ai_review_reason(pair: Dict[str, Any], always_reviewed: Set[int], threshold: float) -> Dict[str, Any]:
    """Whether the AI (Gemini) reviewed this pair, and why or why not."""
    rating = pair["scores"].get("overall_coherence")
    if pair.get("found_by_full_check"):
        return {"reviewed": True, "reason": "Found by the check that reads the whole paper; a second AI review confirmed the disagreement."}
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
    """Would the pairing rules compare these two sections without any user choice?"""
    if index_b == index_a + 1:
        return True
    if not any_roles:
        return True
    return frozenset((_role(sections, roles, index_a), _role(sections, roles, index_b))) in CROSS_ROLE_PAIRS


def rule_pairs_to_rate(sections: List[Dict[str, Any]], roles: Dict[str, str], have: Set[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Pairs the rules require that the worker did not return: every neighbour pair (each part with the next, first to last, so none
    is skipped), and the far-apart pairs of API_CROSS_ROLE_PAIRS (the worker does not know those rules yet)."""
    neighbours = [(i, i + 1) for i in range(len(sections) - 1) if (i, i + 1) not in have]
    if not has_roles(sections, roles):
        return neighbours
    return neighbours + [(i, j) for i in range(len(sections)) for j in range(i + 2, len(sections))
                         if (i, j) not in have and frozenset((_role(sections, roles, i), _role(sections, roles, j))) in API_CROSS_ROLE_PAIRS]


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
            elif not default_pair(i, j, sections, roles, any_roles):
                role_a, role_b = _role(sections, roles, i), _role(sections, roles, j)
                reason = (f"Not neighbours, and their roles ({ROLE_LABELS.get(role_a, role_a)} and {ROLE_LABELS.get(role_b, role_b)}) "
                          "are not roles that must agree.")
            else:
                reason = "Left out of this report."
            not_compared.append({"section_a": sections[i]["name"], "section_b": sections[j]["name"], "reason": reason})
    neighbours = sum(1 for pair in flow if pair.get("pair_type") == "neighbour")
    return {
        **PAIRING_RULES,
        "sections_compared": [{"name": section["name"], "role": _role(sections, roles, index)} for index, section in enumerate(sections)],
        "excluded_sections": excluded_sections,
        "pairs_compared": len(flow),
        "pairs_by_type": {kind: sum(1 for pair in flow if pair.get("pair_type") == kind)
                          for kind in ("neighbour", "cross_section", "user", "whole_paper")},
        "neighbour_pairs": neighbours,
        "pairs_not_compared": not_compared,
        "user_changes": {"added": [[sections[i]["name"], sections[j]["name"]] for i, j in sorted(overrides.get("include", set()))],
                         "removed": [[sections[i]["name"], sections[j]["name"]] for i, j in sorted(overrides.get("exclude", set()))],
                         "notes": overrides.get("notes", []),
                         "warnings": ["You removed pairs of neighbouring sections, so the flow between them is not checked."]
                         if any(j == i + 1 for i, j in overrides.get("exclude", set())) else []},
    }
