"""Every point lost has a card in "To fix" (scoring-2026-12-01.1).

A report once lost 4 x 5 points to four Minor problems but showed one recommendation: the advice for the other three quoted supporting
text (a diagram or screen description, a label) and was filtered out, while the grade still cost points. Now a graded problem whose
advice is all filtered costs nothing and is not listed, and one whose sentence is already shown for another pair counts once."""
from services.v7_scan import assemble_flow, enforce_severity, flatten_explanations, manuscript_score

PROSE = ("The researchers surveyed the students about how they write their research papers and what makes revising them difficult. "
         "Their answers show which parts of a manuscript most often disagree with one another. ")
KEYS = ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")
DIAGRAM = "Figure 12 presents the Network Design of the system used by the researchers."
REAL = "Resync is designed to benefit anyone involved in the academic research process."


def flow_of(sections):
    raw = [{"index_a": a, "index_b": a + 1, "scores": {"pair_weight": 1, "overall_coherence": 0.8, **{k: 0.8 for k in KEYS}}}
           for a in range(len(sections) - 1)]
    return assemble_flow(sections, raw)


def minor(pair, quote_b, quote_a=None):
    quote_a = quote_a or PROSE.split(". ")[0] + "."
    explanation = {"severity": "Minor", "failed_dimension": "claim_support", "also_failed": {}, "coherence_scores": {},
                   "highlighted_inconsistencies": [{"section": pair["section_a"], "quote": quote_a, "what": "Broad claim", "why": "w"},
                                                   {"section": pair["section_b"], "quote": quote_b, "what": "Broad claim", "why": "w"}],
                   "recommendations": [{"section": pair["section_b"], "original_sentence": quote_b, "recommended_revision": "Fix it.",
                                        "issue": "The claim is broader than the study."}],
                   "reference_list": [], "bridges": []}
    enforce_severity(explanation, (pair["section_a"], pair["section_b"]))
    pair.update(explanation=explanation, severity=explanation["severity"], failed_dimension=explanation["failed_dimension"])


def test_every_point_lost_has_a_recommendation():
    sections = [{"name": "Related Studies", "text": PROSE},
                {"name": "Research Methodology", "text": REAL + " " + PROSE},
                {"name": "Network Design", "text": DIAGRAM + " " + PROSE}]
    flow = flow_of(sections)
    minor(flow[0], REAL)        # a real broad claim: shown and charged
    minor(flow[1], DIAGRAM)     # the AI quoted a diagram description: filtered, so not charged
    findings, recommendations = flatten_explanations(flow, sections)
    _, breakdown = manuscript_score(flow)
    deductions = [d for entry in breakdown.values() for d in entry["deductions"]]
    assert len(recommendations) == 1 and len(deductions) == 1
    assert (deductions[0]["section_a"], deductions[0]["section_b"]) == (recommendations[0]["section_a"], recommendations[0]["section_b"])
    assert breakdown["logical_support"]["score"] == 75.0   # (0.5 + 1) / 2 checks
    assert flow[1]["severity"] == "None" and flow[1]["advice_filtered"] == "Minor"
    assert flow[1]["score_trace"]["checks"]["logical_support"]["rule"] == "advice_filtered"
    assert all(f["pair_order"] == flow[0]["order"] for f in findings)   # the filtered problem is not listed as a finding either


def test_a_sentence_already_shown_for_another_pair_is_charged_once():
    sections = [{"name": "Related Literature", "text": PROSE}, {"name": "Related Studies", "text": REAL + " " + PROSE},
                {"name": "Research Methodology", "text": PROSE}]
    flow = flow_of(sections)
    minor(flow[0], REAL)
    minor(flow[1], PROSE.split(". ")[1].strip(), quote_a=REAL)   # the next pair quotes another sentence, but its advice repeats REAL
    flow[1]["explanation"]["recommendations"] = [dict(flow[0]["explanation"]["recommendations"][0])]
    _, recommendations = flatten_explanations(flow, sections)
    _, breakdown = manuscript_score(flow)
    assert len(recommendations) == 1
    assert sum(len(entry["deductions"]) for entry in breakdown.values()) == 1
    assert flow[1]["score_trace"]["checks"]["logical_support"]["status"] == "same_issue"


def test_a_shown_problem_still_costs_its_points():
    sections = [{"name": "Objectives", "text": PROSE}, {"name": "Results", "text": REAL + " " + PROSE}]
    flow = flow_of(sections)
    minor(flow[0], REAL)
    _, recommendations = flatten_explanations(flow, sections)
    _, breakdown = manuscript_score(flow)
    assert len(recommendations) == 1 and breakdown["logical_support"]["score"] == 50.0   # one check at 0.5
