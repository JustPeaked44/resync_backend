"""Candidate scoring profiles. Every profile is OFF by default; with none switched on the scores are exactly what they were.

Switch profiles on with the SCORING_PROFILES environment variable, a comma-separated list of the names below (for example
SCORING_PROFILES=applicability_v1). It is read on every call, so a test can set it with monkeypatch.setenv.

Nothing here is adopted. A profile becomes the default only when the owner says so, and then SCORING_VERSION is bumped.

(Pattern borrowed from feature/method-basis services/scoring_profiles.py, and nothing else: a registry of named candidates,
each with a status and a description, "current" meaning no profile. No code or values were copied.)
"""
import os
from typing import Dict, List

# What the running server applies when SCORING_PROFILES is not set (owner decision 2026-12-13: stricter checking, 1/5/15 points).
# SCORING_PROFILES=none switches them all off. Code that imports this package without starting the server is unchanged.
SERVER_PROFILES = "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1,penalty_v1"

PROFILES: Dict[str, Dict[str, str]] = {
    "applicability_v1": {
        "status": "candidate",
        "what": "Which of the four parts apply to a pair follows the relationship of its two sections (Context: an aim section; "
                "Operational: the methodology; Logical: claims against what they rest on, or the abstract; Evidence: unrestricted). "
                "A part that does not apply is not applicable, never a pass, and the AI review is told which parts apply "
                "(services/applicability.py).",
    },
    "evidence_v1": {
        "status": "candidate",
        "what": "Only role pairs with a source or an accepted reason are compared (provisional pairs are held); a problem needs support "
                "from the manuscript, or a confirmed absence; screen walkthroughs and descriptions carry no finding; a lost point is "
                "never worth more than in an area with three checks (services/evidence.py).",
    },
    "coverage_v1": {
        "status": "candidate",
        "what": "Each of the four areas is reviewed on its own and a pass must quote both sides; an area with no proof shows the "
                "model's estimate, marked as such and left out of the overall score (services/coverage.py). Needs applicability_v1 "
                "and evidence_v1.",
    },
    "count_estimates_v1": {
        "status": "candidate",
        "what": "With coverage_v1: an area shown as the model's estimate also counts in the overall score, and the report says it "
                "does (services/coverage.py).",
    },
    "proof_v1": {
        "status": "candidate",
        "what": "No points without a shown finding: a listed pairing, both sides quoted (or the promise and where it was searched "
                "for), found in this scan; the rest is listed under To check. An area that was not fully evaluated is 'Not "
                "verified': no model estimate, left out of the overall score (services/proof_gate.py). Needs coverage_v1.",
    },
    "understanding_v1": {
        "status": "candidate",
        "what": "Sections are understood before they are compared: template headings are matched by meaning as well as words, "
                "unrecognised sections are classified from their text, and each pair review is told the evidence expected from "
                "both sections (services/understanding.py).",
    },
    "revisions_v1": {
        "status": "candidate",
        "what": "A revised paper's scan accounts for every finding of its previous version: resolved, partial, unresolved or new, "
                "and shows how the scores moved (services/revision.py).",
    },
    "penalty_v1": {
        "status": "candidate",
        "what": "Each verified finding takes points off its area: Minor 1, Moderate 5, Critical 15 (the first two are the weights of "
                "Freitag et al. 2021, adapted from translation quality; not validated on theses). A model rating alone costs "
                "nothing (services/v7_scan.py).",
    },
    "numbers_v2": {
        "status": "candidate",
        "what": "Quantity-matching number check: only the same quantity in two sections can pass or fail.",
    },
    "skim_v1": {
        "status": "candidate",
        "what": "Windowed skim: overlapping windows of every section, weakest-link pair score.",
    },
}


def active() -> List[str]:
    """The profiles switched on, in the order listed. Unknown names are ignored."""
    names = [name.strip() for name in os.getenv("SCORING_PROFILES", "").split(",")]
    return [name for name in names if name in PROFILES]


def enabled(name: str) -> bool:
    return name in active()
