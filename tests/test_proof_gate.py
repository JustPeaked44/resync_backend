"""Profile proof_v1: no points without a shown finding, and no model estimate shown as a score."""
from services import applicability, coverage, proof_gate

CLAIM = "The app improved the grades of every student who used it."
FINDING = "Grades of the students did not change after using the app."
PLAN = ("1. Increase awareness of leadership styles.\nSpecific Objectives | Activities/Strategies | Person(s) Responsible | "
        "Time Frame | Resources needed | Success Indicators")
SECTIONS = [{"name": "results", "role": "results", "text": FINDING}, {"name": "conclusion", "role": "conclusion", "text": CLAIM},
            {"name": "general objectives", "role": "objectives", "text": PLAN}]
ROLES = {s["name"]: s["role"] for s in SECTIONS}


def _pair(items, references=(), part="claim_support", names=("results", "conclusion")):
    recs = [{"original_sentence": i["quote"], "category": "claims"} for i in items]
    return {"section_a": names[0], "section_b": names[1], "severity": "Moderate", "failed_dimension": part,
            "explanation": {"severity": "Moderate", "failed_dimension": part, "highlighted_inconsistencies": list(items),
                            "reference_list": list(references), "recommendations": recs}}


def _item(**extra):
    return {"section": "conclusion", "quote": CLAIM, "what": "Overstated", "why": "The results show no change.", **extra}


def test_a_finding_with_both_sides_keeps_its_points():
    pair = _pair([_item()], [{"section": "results", "sentence": FINDING}])
    out = proof_gate.apply([pair], SECTIONS, ROLES)
    assert pair["severity"] == "Moderate" and not out["to_check"]
    assert [q["quote"] for q in out["proof"][0]["quotes"]] == [CLAIM, FINDING]


def test_one_sided_stale_and_invented_findings_take_no_points():
    for item, reason in ((_item(), proof_gate.ONE_SIDE), (_item(source="revision"), proof_gate.STALE),
                         (_item(quote="Words that are not in the paper at all."), "The quoted words are not in the current paper.")):
        pair = _pair([item], [{"section": "results", "sentence": FINDING}] if item.get("source") else [])
        out = proof_gate.apply([pair], SECTIONS, ROLES)
        assert pair["severity"] == "None" and pair["explanation"]["recommendations"] == []
        assert out["to_check"][0]["reason"] == reason


def test_one_conflict_is_charged_in_one_area_only():
    pair = _pair([_item()], [{"section": "results", "sentence": FINDING}])
    pair["explanation"]["also_failed"] = {"objectives_alignment": "Moderate"}   # no finding of its own
    proof_gate.apply([pair], SECTIONS, ROLES)
    assert pair["explanation"]["also_failed"] == {} and pair["failed_dimension"] == "claim_support"
    other = _item(section="results", quote=FINDING)   # the other side of the same conflict, filed under a second area
    pair = _pair([_item(), other], [{"section": "results", "sentence": FINDING}])
    pair["explanation"]["recommendations"][1]["category"] = "numeric"
    pair["explanation"]["also_failed"] = {"numeric_consistency": "Moderate"}
    out = proof_gate.apply([pair], SECTIONS, ROLES)
    assert [p["part"] for p in out["proof"]] == ["claim_support"]


def test_every_listed_pairing_names_its_backing():
    for part, entries in applicability.PAIR_LISTS.items():
        assert set(applicability.BACKING[part]) == set(entries) | set(applicability.PROOF_PAIRS.get(part, {})), part
    assert "JBI" in applicability.basis("claim_support", "results", "conclusion")
    assert applicability.basis("methodology_fit", "results", "conclusion") is None


def test_a_likely_false_alarm_is_held_back():
    hedged = _item(what="A result above p = 0.05 is called significant", quote="A borderline significant decrease, p = 0.06.")
    assert proof_gate.doubtful(hedged) == proof_gate.HEDGED
    assert proof_gate.doubtful(dict(hedged, quote="A significant decrease, p = 0.06.")) is None
    gwa = {"section": "results", "quote": "The mean average of the 210 students was 86.7.", "what": "Different number of respondents"}
    graded = {"section": "research design", "quote": "The respondents were 210 Grade 9 and Grade 10 students."}
    assert proof_gate.doubtful(gwa, graded) == proof_gate.GRADE
    assert proof_gate.doubtful(gwa, dict(graded, quote="The respondents were 180 Grade 10 students.")) is None
    count = {"section": "results", "quote": "Although 10 respondents are Filipino-Americans, few.", "what": "Different number of respondents"}
    assert proof_gate.doubtful(count) == proof_gate.SUBGROUP
    cited = dict(count, section="introduction", quote="A study of 153 nurses (Cruz, 2020) found stress.")
    assert proof_gate.doubtful(cited) == proof_gate.CITED
    assert proof_gate.doubtful(dict(cited, section="methodology")) is None


def test_an_aim_that_differs_between_abstract_and_results_is_a_listed_context_pairing(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1")
    assert "objectives_alignment" not in applicability.parts_for("abstract", "results")   # unchanged without proof_v1
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1")
    assert "objectives_alignment" in applicability.parts_for("abstract", "results")
    assert "claim_support" in applicability.parts_for("methodology", "discussion")


def test_both_quotes_count_outside_the_list_and_so_does_an_error_inside_one_sentence():
    both = [{"section": "results", "sentence": FINDING}]
    pair = _pair([_item()], both, part="methodology_fit")
    assert proof_gate.apply([pair], SECTIONS, ROLES)["to_check"] == [] and pair["severity"] == "Moderate"
    pair = _pair([_item(within=True)], part="numeric_consistency")
    proof_gate.apply([pair], SECTIONS, ROLES)
    assert pair["severity"] == "Moderate" and pair["within_section"] == "conclusion"


def test_the_objectives_of_a_proposed_action_plan_are_not_the_study_objectives():
    assert proof_gate.plan_roles(SECTIONS, ROLES)["general objectives"] == "recommendations"
    assert proof_gate.plan_roles(SECTIONS, ROLES)["results"] == "results"


def test_an_unverified_area_has_no_number_and_is_left_out_of_the_overall(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,coverage_v1,proof_v1,count_estimates_v1")
    flow = [{"section_a": "results", "section_b": "conclusion", "severity": "None", "roles": {"section_a": "results", "section_b": "conclusion"},
             "scores": {"overall_coherence": 0.6, "claim_support": 0.64}}]
    breakdown = {name: {"score": 100.0, "items": 1, "deductions": []} for name in coverage.NAMES.values()}
    agree = [{"verdict": "agree", "section_a": "results", "section_b": "conclusion"}]
    status = {"area_review": {part: {"status": "ran", "comparisons": agree if part == "claim_support" else []} for part in coverage.NAMES}}
    out, overall = coverage.finalize(breakdown, flow, status)
    assert out["logical_support"]["score"] == 100.0 and out["logical_support"]["coverage"]["state"] == "checked"
    assert out["operational_alignment"]["score"] == "N/A" and overall == 100.0
    assert [e["coverage"]["state"] for e in out.values()].count("checked") == 1


def test_a_partly_reviewed_area_is_not_verified(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "coverage_v1,proof_v1")
    pair = {"section_a": "results", "section_b": "conclusion", "roles": {"section_a": "results", "section_b": "conclusion"},
            "scores": {"overall_coherence": 0.6, "claim_support": 0.64}}
    flow = [dict(pair, severity="None"), dict(pair, severity=None)]
    breakdown = {name: {"score": 100.0, "items": 1, "deductions": []} for name in coverage.NAMES.values()}
    status = {"area_review": {part: {"status": "ran", "agree": 2} for part in coverage.NAMES}}
    out, overall = coverage.finalize(breakdown, flow, status)
    assert out["logical_support"]["score"] == "N/A" and out["logical_support"]["coverage"]["note"] == "Partially checked: 1 of 2 pairings."
    assert overall is None


def test_a_serious_problem_with_no_advice_still_costs_points_and_gets_a_card(monkeypatch):
    from services.v7_scan import assemble_flow, flatten_explanations, manuscript_score
    sections = [{"name": "Objectives", "text": "This study explores why patients adopt folk medicine in their town."},
                {"name": "Conclusion", "text": "The study found that humor significantly enhanced the attention of the students."}]
    keys = ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")

    def scored():
        flow = assemble_flow(sections, [{"index_a": 0, "index_b": 1,
                                         "scores": {"pair_weight": 1, "overall_coherence": 0.8, **{k: 0.8 for k in keys}}}])
        explanation = {"severity": "Critical", "failed_dimension": "objectives_alignment", "also_failed": {}, "coherence_scores": {},
                       "highlighted_inconsistencies": [{"section": "Conclusion", "quote": sections[1]["text"],
                                                        "what": "A different study", "why": "Not about the research problem."}],
                       "recommendations": [], "reference_list": [], "bridges": []}
        flow[0].update(explanation=explanation, severity="Critical", failed_dimension="objectives_alignment")
        _, cards = flatten_explanations(flow, sections)
        return flow[0], cards, manuscript_score(flow)[0]

    monkeypatch.setenv("SCORING_PROFILES", "proof_v1")
    pair, cards, score = scored()
    assert pair["severity"] == "Critical" and score < 100
    assert [card["section"] for card in cards] == ["Conclusion"]
    monkeypatch.setenv("SCORING_PROFILES", "")
    pair, cards, score = scored()   # default behaviour is unchanged: without advice the grade is withdrawn
    assert pair["advice_filtered"] == "Critical" and not cards


def test_a_long_paper_still_compares_the_front_parts_under_proof_v1(monkeypatch):
    from services import pairing
    names = ["abstract", "introduction", "related literature", "objectives", "methodology", "results", "conclusion"]
    roles = dict(zip(names, ["abstract", "introduction", "literature", "objectives", "methodology", "results", "conclusion"]))
    sections = [{"name": n, "text": "word " * 60} for n in names]
    for k in range(12):
        sections.append({"name": f"part {k}", "text": "word " * 60})
        roles[f"part {k}"] = "methodology"
    monkeypatch.setenv("SCORING_PROFILES", "proof_v1")
    compared = {i for pair in pairing.rule_pairs(sections, roles) for i in pair}
    assert {0, 1, 2, 3} <= compared
    assert (2, 6) in pairing.rule_pairs(sections, roles)   # the literature against the conclusion


def test_a_conflict_quoted_from_both_sides_counts_outside_the_pairing_list(monkeypatch):
    from services import proof_gate, v7_scan
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1")
    sections = [{"name": "related literature", "text": "The score is computed with an embedding method."},
                {"name": "network design", "text": "A custom PyTorch model computes the score."}]
    item = {"section": "network design", "quote": sections[1]["text"], "what": "Two methods", "why": "They differ."}
    pair = {"section_a": "related literature", "section_b": "network design", "severity": "Moderate", "failed_dimension": "methodology_fit",
            "roles": {"section_a": "literature", "section_b": "methodology"},
            "explanation": {"highlighted_inconsistencies": [item], "recommendations": [], "also_failed": {},
                            "reference_list": [{"section": "related literature", "sentence": sections[0]["text"]}]}}
    held = proof_gate.apply([pair], sections, {"related literature": "literature", "network design": "methodology"})
    assert pair["severity"] == "Moderate" and held["proof"] and not held["to_check"]
    assert v7_scan._check(pair, "methodology_fit")[3] == "Moderate"
