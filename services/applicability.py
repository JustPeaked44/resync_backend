"""Profile applicability_v1 (OFF by default): each of the four parts has its OWN list of section pairs.

PAIR_LISTS is the whole rule: a part is judged on a pair only when the pair's two roles are on that part's list, and each entry says why.
Nothing is on a list by default. A pair is on several lists only when each list states its own reason. With profile evidence_v1 the
pairs that are generated are the ones on these lists (provisional ones are held, FINDINGS_ONLY ones are not generated on their own).

Two things are not decided by the lists:
  - a problem quoted from both sections is charged to the part it is about (the quotes show the part applies to that pair);
  - a section with no recognised role can only be asked whether it belongs to the same study and whether shared figures agree.
Parts use the internal score keys: objectives_alignment = Context, methodology_fit = Operational, claim_support = Logical,
numeric_consistency = Evidence.

The table of sources. A role pair with an entry in SOURCED is "sourced": the published checklist items listed there back the DEFINITION
of the part for that pair. Sources: only the ones the owner gave; everything else is "design choice, pending expert validation".
None is attached from memory.
"""
from typing import Any, Dict, Optional, Tuple

DESIGN = "design choice, pending expert validation"
PARTS = ("objectives_alignment", "methodology_fit", "claim_support", "numeric_consistency")
PART_LABEL = {"objectives_alignment": "Context", "methodology_fit": "Operational", "claim_support": "Logical",
              "numeric_consistency": "Evidence"}

JBI_2 = "JBI Critical Appraisal Checklist for Qualitative Research, item 2 (also CONSORT 2025 items 7 and 14)"
JBI_3_5 = "JBI Critical Appraisal Checklist for Qualitative Research, items 3, 4, 5"
JBI_10 = "JBI Critical Appraisal Checklist for Qualitative Research, item 10"
CONSORT_INTERPRETATION = "CONSORT item 22 (2010 numbering) / item 29 (2025 numbering), interpretation consistent with results"
CONSORT_1B = "CONSORT item 1b"
CONSORT_NUMBERS = "CONSORT items 16a, 22a, 26 (2025 numbering)"

# {frozenset of two roles: {part: source}}: the checklist items behind the definition of a part for this pair (they never remove a part).
SOURCED: Dict[frozenset, Dict[str, str]] = {
    frozenset(("objectives", "methodology")): {"methodology_fit": JBI_2},
    frozenset(("methodology", "results")): {"methodology_fit": JBI_3_5, "numeric_consistency": CONSORT_NUMBERS},
    frozenset(("methodology", "discussion")): {"methodology_fit": JBI_3_5},
    frozenset(("results", "conclusion")): {"claim_support": JBI_10},
    frozenset(("results", "discussion")): {"claim_support": CONSORT_INTERPRETATION},
}
# The abstract against any other section: Context and Logical count (the owner's source says "Context/Logical, Abstract<->other sections").
ABSTRACT_COUNTS = {"objectives_alignment": CONSORT_1B, "claim_support": CONSORT_1B}
# Roles the abstract rule covers: every real section role (not "body" or unrecognised sections, which stay unreviewed).
ABSTRACT_WITH = ("introduction", "objectives", "literature", "methodology", "results", "discussion", "conclusion", "recommendations")


KNOWN_ROLES = frozenset(ABSTRACT_WITH + ("abstract",))
SOURCE_NOTE = ("Each part has its own list of pairs. A source names the checklist item behind the part's definition for that pair; "
               "every other entry is a design choice, pending expert validation. A source does not mean the pair is"
               " settled for the other parts.")


def _list(*entries):
    return {frozenset((a, b)): why for a, b, why in entries}


# One list per part. Every entry: the two roles, and why THIS part compares them. All reasons are design choices pending expert
# validation, except where SOURCED above names a checklist item.
PAIR_LISTS: Dict[str, Dict[frozenset, str]] = {
    # Context: sections that establish the problem, purpose, objectives and intended outcomes.
    "objectives_alignment": _list(
        ("introduction", "objectives", "The objectives should respond to the problem the introduction raises."),
        ("introduction", "conclusion", "The conclusion should answer the problem raised at the start."),
        ("objectives", "results", "The findings should report an outcome for each objective."),
        ("objectives", "discussion", "The discussion should interpret the findings against the objectives."),
        ("objectives", "conclusion", "The conclusion should answer each objective."),
        ("abstract", "objectives", "The abstract should state the same aims."),
        ("abstract", "conclusion", "The abstract should reach the same outcome.")),
    # Operational: objectives, design, participants, procedures and implementation.
    "methodology_fit": _list(
        ("objectives", "methodology", "The methods should be able to answer each objective."),
        ("methodology", "methodology", "The design described should match the procedure and implementation described."),
        ("methodology", "results", "The findings should come from the participants, instruments and procedure described."),
        ("methodology", "discussion", "The discussion should stay within what the methods can support."),
        ("abstract", "methodology", "The abstract should describe the methods that were used.")),
    # Evidence: figures about the same thing. Judged only when both sections hold figures.
    "numeric_consistency": _list(
        ("methodology", "methodology", "The same figure or version stated in two method sections should agree."),
        ("methodology", "results", "Sample sizes and counts reported should match those planned or obtained."),
        ("methodology", "discussion", "Figures discussed should match those in the methods."),
        ("methodology", "conclusion", "Figures repeated in the conclusion should match the methods."),
        ("results", "results", "The same statistic reported twice should agree."),
        ("results", "discussion", "Figures discussed should match those reported."),
        ("results", "conclusion", "Figures in the conclusion should match those reported."),
        ("results", "recommendations", "Figures cited by a recommendation should match those reported."),
        ("discussion", "conclusion", "Figures in the conclusion should match the discussion."),
        ("abstract", "methodology", "Sample sizes in the abstract should match the methods."),
        ("abstract", "results", "Figures in the abstract should match the findings."),
        ("abstract", "conclusion", "Figures in the abstract should match the conclusion.")),
    # Logical: findings, discussion, conclusions and recommendations, and whether claims are supported.
    "claim_support": _list(
        ("results", "discussion", "Interpretations should be supported by the findings."),
        ("results", "conclusion", "Conclusions should claim only what the findings show."),
        ("results", "recommendations", "Recommendations should rest on the findings."),
        ("methodology", "conclusion", "Conclusions should not claim more than the methods can support."),
        ("discussion", "conclusion", "The conclusion should agree with the interpretation."),
        ("discussion", "recommendations", "Recommendations should follow from the discussion."),
        ("discussion", "literature", "Claimed agreement with earlier work should match what that work says."),
        ("conclusion", "conclusion", "Recommendations should follow from the conclusions."),
        ("conclusion", "recommendations", "Recommendations should follow from the conclusions."),
        ("abstract", "results", "The abstract's claims should be supported by the findings."),
        ("abstract", "conclusion", "The abstract's conclusion should be the paper's conclusion.")),
}

# Added under profile proof_v1 only (OFF by default): pairings where the test sets planted a real conflict that no list covered, so
# the proof check would have held it back. Design choice, pending expert validation.
PROOF_PAIRS: Dict[str, Dict[frozenset, str]] = {
    "objectives_alignment": _list(
        ("abstract", "methodology", "The study described in the methods should be the one the abstract sets out to do."),
        ("abstract", "results", "The findings should report on the aim the abstract states.")),
    "claim_support": _list(
        ("abstract", "methodology", "The abstract should not claim more than the methods can show."),
        ("methodology", "results", "What the findings claim should be something the stated analysis can show."),
        ("methodology", "discussion", "The interpretation should not claim more than the methods can show."),
        ("objectives", "conclusion", "A conclusion should not claim more than the study set out to show.")),
}

# Listed, but not generated as a pair of their own: a paper often has many sections of this one role (seven method sections make 21
# pairs), most about different things. The whole-paper check reads them all, and a contradiction it confirms is counted here.
FINDINGS_ONLY = frozenset((frozenset(("methodology",)),))

UNRECOGNISED = {"objectives_alignment": "Whether both sections belong to the same study.",
                "numeric_consistency": "Figures both sections state should agree."}


def entry_for(role_a: Optional[str], role_b: Optional[str]) -> Optional[Dict[str, str]]:
    """{part: source} listed for the pair, or None when the pair has no sourced entry."""
    roles = frozenset((role_a, role_b))
    if roles in SOURCED:
        return SOURCED[roles]
    if "abstract" in roles and len(roles) == 2 and (roles - {"abstract"}) <= set(ABSTRACT_WITH):
        return ABSTRACT_COUNTS
    return None


# What each section has to supply for a comparison in each part (design choice, pending expert validation).
EXPECTED = {
    "objectives_alignment": {
        "abstract": "the aim and outcome the summary states", "introduction": "the problem and purpose raised",
        "objectives": "each objective or research question", "results": "the outcome reported for each objective",
        "discussion": "how the findings answer the objectives", "conclusion": "the answer given to the problem and objectives",
        "literature": "the gap the study says it addresses", "methodology": "what the study set out to build or examine",
        "recommendations": "what is proposed in response to the study"},
    "methodology_fit": {
        "abstract": "the method the summary states", "objectives": "what each objective requires to be done or measured",
        "methodology": "the design, participants, instruments and procedure", "results": "who and what the findings came from",
        "discussion": "what the interpretation assumes was done"},
    "numeric_consistency": {
        "abstract": "figures the summary states", "introduction": "figures stated about the study",
        "methodology": "planned counts, versions, settings and measures, with what each counts",
        "results": "obtained counts and statistics, with population, phase and denominator",
        "discussion": "figures repeated or interpreted", "conclusion": "figures the conclusion rests on",
        "recommendations": "figures a recommendation relies on"},
    "claim_support": {
        "abstract": "claims the summary makes", "introduction": "claims about what the study shows",
        "objectives": "what the study says it will show", "literature": "prior claims the discussion leans on",
        "methodology": "what the design is able to show", "results": "the findings that could support a claim",
        "discussion": "the interpretation drawn", "conclusion": "each conclusion drawn", "recommendations": "each recommendation made"},
}


def expected(part, role_a, role_b):
    """(what the first section should supply, what the second should) for a comparison in this part."""
    table = EXPECTED[part]
    return table.get(role_a, "what it says on the matter"), table.get(role_b, "what it says on the matter")


def matrix():
    """Every listed comparison: source, target, part, why, what backs it and the evidence expected from each side."""
    rows = []
    for part in PARTS:
        for roles, why in PAIR_LISTS[part].items():
            source, target = (sorted(roles) * 2)[:2] if len(roles) == 1 else sorted(roles, key=lambda r: PAPER_ORDER.index(r))
            first, second = expected(part, source, target)
            rows.append({"source": source, "target": target, "part": part, "why": why,
                         "basis": (entry_for(source, target) or {}).get(part, DESIGN),
                         "expected_source": first, "expected_target": second})
    return rows


PAPER_ORDER = ("abstract", "introduction", "objectives", "literature", "methodology", "results", "discussion", "conclusion",
               "recommendations")


# How directly a published source backs each entry of PAIR_LISTS: "A" names the link, "B" supports it in part, "C" is Resync's own
# rule. Shown with a finding; it never changes a score. The four-category grouping itself awaits expert validation.
_SIGSOFT = "ACM SIGSOFT Empirical Standards, General Standard"
_JARS = "APA JARS-Quant, Table 1 (2024)"
_KAMEL = "Kamel & El-Sobky (2023)"
_ICMJE = "ICMJE, Preparing a manuscript"
_JBI = "JBI Checklist for Qualitative Research (2024), item "
_PANGKET = "Pangket et al. (2023)"
_REPEATED = ("C", "")   # a repeated figure keeps its value
BACKING = {part: {frozenset((a, b)): (grade, source) for a, b, grade, source in entries} for part, entries in {
    "objectives_alignment": (
        ("introduction", "objectives", "B", "Jose (2026); " + _JARS), ("introduction", "conclusion", "A", "Mullins & Kiley (2002)"),
        ("objectives", "results", "A", _SIGSOFT), ("objectives", "discussion", "A", _JARS), ("objectives", "conclusion", "A", _SIGSOFT),
        ("abstract", "objectives", "A", _KAMEL), ("abstract", "conclusion", "B", _ICMJE),
        ("abstract", "methodology", "B", _KAMEL), ("abstract", "results", "B", _KAMEL)),
    "methodology_fit": (
        ("objectives", "methodology", "A", _JBI + "2"), ("methodology", "methodology", "A", _JBI + "3"),
        ("methodology", "results", "A", _JBI + "4"), ("methodology", "discussion", "A", _JBI + "5"),
        ("abstract", "methodology", "B", "Li et al. (2017)")),
    "numeric_consistency": (
        ("abstract", "methodology", "A", _KAMEL), ("abstract", "results", "A", _KAMEL), ("abstract", "conclusion", "B", _KAMEL),
        ("methodology", "results", "A", _JARS), ("results", "results", "B", "Sahbaz et al. (2026)"),
        ("results", "discussion", *_REPEATED), ("results", "conclusion", *_REPEATED), ("results", "recommendations", *_REPEATED),
        ("methodology", "methodology", *_REPEATED), ("methodology", "discussion", *_REPEATED),
        ("methodology", "conclusion", *_REPEATED), ("discussion", "conclusion", *_REPEATED)),
    "claim_support": (
        ("results", "conclusion", "A", _JBI + "10"), ("discussion", "conclusion", "A", _JBI + "10"),
        ("results", "discussion", "A", _JARS), ("results", "recommendations", "A", "Gottardi et al."),
        ("abstract", "results", "A", _KAMEL), ("abstract", "conclusion", "B", _ICMJE), ("methodology", "conclusion", "B", _SIGSOFT),
        ("discussion", "literature", "B", _JARS + "; Baethge & Jergas (2025)"), ("discussion", "recommendations", "B", _PANGKET),
        ("conclusion", "recommendations", "B", _PANGKET), ("conclusion", "conclusion", "B", _PANGKET),
        ("abstract", "methodology", "B", _SIGSOFT), ("methodology", "results", "B", _SIGSOFT),
        ("methodology", "discussion", "B", _SIGSOFT), ("objectives", "conclusion", "B", _SIGSOFT)),
}.items()}


def basis(part: str, role_a: Optional[str], role_b: Optional[str]) -> Optional[str]:
    """In words, what backs comparing these two sections for this part; None when the pairing is not listed. Only a source that was
    checked (pairing_framework.VERIFIED) is ever named."""
    from services import pairing_framework
    grade, source = BACKING.get(part, {}).get(frozenset((role_a, role_b)), (None, None))
    if grade in ("A", "B"):
        source = "; ".join(name.strip() for name in source.split(";") if pairing_framework.verified_sources(name))
        if not source:
            return "Resync's own rule (the source first named for it could not be verified), awaiting expert review."
    if grade is None:
        return None
    if grade == "C":
        return "Resync's own rule (a repeated figure keeps its value), awaiting expert review."
    return f"{'Source' if grade == 'A' else 'Partly supported by'}: {source}."


def parts_for(role_a: Optional[str], role_b: Optional[str]) -> Dict[str, str]:
    """{part: why} for the lists this pair is on."""
    roles = frozenset((role_a, role_b))
    if role_a not in KNOWN_ROLES or role_b not in KNOWN_ROLES:
        return dict(UNRECOGNISED)
    from services import scoring_profiles
    found = {part: entries[roles] for part, entries in PAIR_LISTS.items() if roles in entries}
    if scoring_profiles.enabled("proof_v1"):
        found.update({part: entries[roles] for part, entries in PROOF_PAIRS.items() if roles in entries})
    return found


def listed(role_a: Optional[str], role_b: Optional[str]) -> bool:
    """Is this pair on any part's list, and generated on its own?"""
    roles = frozenset((role_a, role_b))
    return roles not in FINDINGS_ONLY and any(roles in entries for entries in PAIR_LISTS.values())


def cells_for(role_a: Optional[str], role_b: Optional[str]) -> Dict[str, Any]:
    """The report for one pair: {"status": "sourced"|"design"|"unreviewed", "cells": {part: {"counts", "source", "rule"}}}."""
    sources = entry_for(role_a, role_b) or {}
    why = parts_for(role_a, role_b)
    known = role_a in KNOWN_ROLES and role_b in KNOWN_ROLES
    cells = {part: {"counts": part in why, "rule": why.get(part, "Not on this part's list of pairs."),
                    "source": sources.get(part, DESIGN), "rule_basis": DESIGN} for part in PARTS}
    status = "unreviewed" if not known else ("sourced" if sources else "design")
    return {"status": status, "note": SOURCE_NOTE, "cells": cells}


def pair_roles(pair: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    roles = pair.get("roles") or {}
    return roles.get("section_a"), roles.get("section_b")


def part_counts(pair: Dict[str, Any], part: str) -> bool:
    return cells_for(*pair_roles(pair))["cells"][part]["counts"]


def pair_report(pair: Dict[str, Any]) -> Dict[str, Any]:
    """What goes in the pair's score_trace when the profile is on: the parts counted and the parts not applicable, with sources."""
    report = cells_for(*pair_roles(pair))
    return {"profile": "applicability_v1", "status": report["status"], "note": report["note"],
            "counted": [PART_LABEL[p] for p in PARTS if report["cells"][p]["counts"]],
            "not_applicable": [PART_LABEL[p] for p in PARTS if not report["cells"][p]["counts"]],
            "cells": {PART_LABEL[p]: report["cells"][p] for p in PARTS}}
