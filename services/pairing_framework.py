"""The four categories as a framework for validating pairings. They label pairings; they are NOT scored (scoring-2026-12-15).

Each category names one kind of agreement a pairing can test. A pairing is valid only when it has its own entry in
services/applicability.PAIR_LISTS (with a reason). The category never makes a pairing valid by itself.

Sources: only works whose publication details were checked (Crossref) and whose abstract or text was read; the pairing-level sources
are the ones already in applicability.BACKING. A rule with no source is a DESIGN CHOICE, pending expert validation, and is reported
as one. None of this has been validated against expert judgement: see docs/PAIRING_FRAMEWORK.md for what remains open.
"""
from typing import Any, Dict, List

DESIGN = "design choice, pending expert validation"

CATEGORIES: Dict[str, Dict[str, Any]] = {
    "Context": {
        "key": "objectives_alignment",
        "question": "Does each part still serve the problem and objectives, and is each objective answered?",
        "principle": "Consistency of purpose: the problem, purpose and research questions of a study should agree with one another.",
        "applies_when": "One side states what the study is for (problem, aim, objectives, abstract) and the other is the part that "
                        "should serve or answer it.",
        "not_applicable_when": "Neither side states or answers the study's purpose; a section is background only.",
        "evidence_examined": "The aim or objective as written, and the outcome, interpretation or conclusion that should answer it.",
        "literature": ["Newman & Covrig (2013), doi:10.1002/nha.20009: consistency among title, problem statement, purpose and research questions"],
        "limit": "Covers the opening parts of a study. Carrying the idea to results and conclusions rests on reporting standards "
                 "listed per pairing, or is a design choice.",
    },
    "Operational": {
        "key": "methodology_fit",
        "question": "Can the method answer the objectives, and did it produce what is reported?",
        "principle": "Methodological coherence: the question matches the method, which matches the data and the analysis.",
        "applies_when": "One side describes how the work was done or had to be done, and the other states what it must achieve or "
                        "reports what it produced.",
        "not_applicable_when": "The study has no stated procedure, or the section only describes a design artefact (screens, diagrams).",
        "evidence_examined": "The design, participants, instruments and procedure, against the objective or the reported outcome.",
        "literature": ["Morse et al. (2002), doi:10.1177/160940690200100202: methodological coherence (qualitative research)"],
        "limit": "Written for qualitative research. Its use for system-development theses is a design choice.",
    },
    "Logical": {
        "key": "claim_support",
        "question": "Is each claim no stronger than what supports it?",
        "principle": "Argument structure: a claim rests on data through a warrant, and its strength should match the support.",
        "applies_when": "One side is an interpretation, conclusion or recommendation and the other is what it rests on.",
        "not_applicable_when": "Both sides only report findings, or the claim is explicitly a hypothesis for future work.",
        "evidence_examined": "The claim as worded (hedging, causal language) against the findings and the design that produced them.",
        "literature": ["Toulmin, The Uses of Argument (updated ed., 2003), doi:10.1017/CBO9780511840005: data, warrant, claim"],
        "limit": "A general theory of argument, not a study of theses. Which section pairs it covers is a design choice unless a "
                 "reporting standard is listed for the pairing.",
    },
    "Evidence": {
        "key": "numeric_consistency",
        "question": "Are the same figures stated the same way everywhere?",
        "principle": "Data accuracy: a figure that appears twice, or is derived from another, must have one value.",
        "applies_when": "Both sides state a quantity, name or version that describes the SAME thing (same group, phase and measure).",
        "not_applicable_when": "The figures describe different groups, phases or measures, or one side holds no figure.",
        "evidence_examined": "Both quoted figures with what each counts: the people or items, the phase, the measure and the denominator.",
        "literature": ["Pitkin et al. (1999), doi:10.1001/jama.281.12.1110: abstract data inconsistent with or absent from the body"],
        "limit": "Studied for abstracts of medical articles. Repeated figures between other sections are a design choice.",
    },
}

# Every source a pairing can cite, checked on 2026-12-16 against Crossref (DOI), arXiv or the publisher's own page. A source named in
# applicability.BACKING that is NOT in this table could not be verified and does not make a pairing count (see basis_for).
VERIFIED = {
    "Kamel & El-Sobky (2023)": "Kamel, El-Sobky (2023). Reporting quality of abstracts and inconsistencies with full text articles in pediatric orthopedic publications. Research Integrity and Peer Review 8. doi:10.1186/s41073-023-00135-3",
    "Mullins & Kiley (2002)": "Mullins, Kiley (2002). 'It's a PhD, not a Nobel Prize': How experienced examiners assess research theses. Studies in Higher Education 27, 369-386. doi:10.1080/0307507022000011507",
    "Li et al. (2017)": "Li, Abbade, Nwosu et al. (2017). A scoping review of comparisons between abstracts and full reports in primary biomedical research. BMC Medical Research Methodology 17. doi:10.1186/s12874-017-0459-5",
    "APA JARS-Quant": "Appelbaum, Cooper, Kline et al. (2018). Journal article reporting standards for quantitative research in psychology: The APA Publications and Communications Board task force report. American Psychologist 73, 3-25. doi:10.1037/amp0000191 (the 2024 update of Table 1 was not checked)",
    "ICMJE, Preparing a manuscript": "ICMJE, Recommendations: Preparing a Manuscript for Submission to a Medical Journal. https://www.icmje.org/recommendations/browse/manuscript-preparation/preparing-for-submission.html",
    "ACM SIGSOFT Empirical Standards": "Ralph, Ali, Baltes, Bianculli et al. (2020). Empirical Standards for Software Engineering Research. arXiv:2010.03525",
    "JBI Checklist for Qualitative Research": "JBI Critical Appraisal Checklist for Qualitative Research (version checked: 2017 PDF, items 1-10). https://jbi.global/critical-appraisal-tools",
    "Baethge & Jergas (2025)": "Baethge, Jergas (2025). Systematic review and meta-analysis of quotation inaccuracy in medicine. Research Integrity and Peer Review 10. doi:10.1186/s41073-025-00173-z",
}
# Named in applicability.BACKING earlier but NOT verifiable: no publication record was found. They never make a pairing count.
UNVERIFIED = ("Jose (2026)", "Sahbaz et al. (2026)", "Gottardi et al.", "Pangket et al. (2023)")


def verified_sources(source: str) -> List[str]:
    """The full references, from VERIFIED, for the sources named in a BACKING string (split on ';')."""
    found = []
    for part in (piece.strip() for piece in source.split(";")):
        for name, reference in VERIFIED.items():
            if part.startswith(name) and reference not in found:
                found.append(reference)
    return found


LABEL_OF_KEY = {entry["key"]: label for label, entry in CATEGORIES.items()}
KEY_OF_LABEL = {label: entry["key"] for label, entry in CATEGORIES.items()}


def basis_for(part_key: str, role_a, role_b) -> Dict[str, Any]:
    """Why comparing these two sections is valid for this category: a VERIFIED published source, or Resync's own rule awaiting validation.
    A source that could not be verified does not count: the pairing is then a design choice."""
    from services import applicability
    grade, source = applicability.BACKING.get(part_key, {}).get(frozenset((role_a, role_b)), (None, None))
    references = verified_sources(source) if grade in ("A", "B") else []
    if references:
        return {"kind": "literature", "strength": "direct" if grade == "A" else "indirect", "sources": references,
                "note": "A published source says these two parts should agree." if grade == "A"
                else "A published source supports this in part; it does not prescribe this exact pairing."}
    unchecked = [name for name in UNVERIFIED if source and name in source]
    return {"kind": "design-decision", "strength": None, "sources": [],
            "note": (f"The source named for it ({', '.join(unchecked)}) could not be verified, so it does not count. " if unchecked else "")
                    + f"Resync's own rule ({DESIGN})."}


# What the published literature does and does not say about grades and points (checked 2026-12-16). Nothing here is a measured accuracy.
SEVERITY_BASIS = {
    "what_is_a_problem": ("Two statements about the same study that conflict, or data in one part that appears nowhere in the other. "
                          "Source: Pitkin et al. (1999), doi:10.1001/jama.281.12.1110; Kamel & El-Sobky (2023), doi:10.1186/s41073-023-00135-3."),
    "grades": ("Grading an inconsistency as major or minor is used in this field (Li et al. 2017, doi:10.1186/s12874-017-0459-5 reports that some "
               "studies separate major from minor), but that review found no single agreed scale. Resync's three grades "
               "(Critical, Moderate, Minor) are therefore a design choice, defined in services/v7_scan.SEVERITY_RULEBOOK."),
    "points": ("Critical 15, Moderate 5, Minor 1: NO published study gives point weights. These are a design choice, UNTUNED, pending "
               "expert validation. Absolute points, so a paper with more compared pairings is not scored more gently."),
    "strictness": ("A pairing is charged once at its worst grade; a sentence is charged once; a score is withheld when a listed pairing "
                   "could not be evaluated; a paper with any Critical issue is marked as such beside the score, whatever the number."),
}


def framework_report() -> Dict[str, Any]:
    """What a report carries so each category's role can be read without the source code."""
    return {"version": "pairing-framework-2026-12-15", "scored": False,
            "note": "The four categories explain why pairings are compared. They are not scored and are not averaged.",
            "severity_basis": SEVERITY_BASIS,
            "validation": "Not validated against expert judgement. Rules without a source are design choices pending expert validation.",
            "categories": {label: {k: v for k, v in entry.items() if k != "key"} for label, entry in CATEGORIES.items()}}
