"""Profile applicability_v1 (OFF by default): which parts count for which pair of sections."""
import copy
import json
from pathlib import Path

import pytest

from services import applicability, scoring_profiles, v7_scan
from services.v7_scan import manuscript_score
from tests.test_characterization import run_current_pipeline

FIXTURES = Path(__file__).parent / "fixtures"
CATEGORY = {"objectives_alignment": "context_alignment", "methodology_fit": "operational_alignment",
            "claim_support": "logical_support", "numeric_consistency": "evidence_consistency"}
ALLOWED_SOURCES = {applicability.JBI_2, applicability.JBI_3_5, applicability.JBI_10, applicability.CONSORT_INTERPRETATION,
                   applicability.CONSORT_1B, applicability.CONSORT_NUMBERS}


def paper11():
    pairs = json.loads((FIXTURES / "paper11_pairs.json").read_text(encoding="utf-8"))["pairs"]
    return copy.deepcopy([p for p in pairs if p.get("adjacent") is False])


def with_roles(flow, sections):
    roles = {s["name"]: s["role"] for s in sections}
    for p in flow:
        p["roles"] = {"section_a": roles[p["section_a"]], "section_b": roles[p["section_b"]]}
    return flow


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1")


def test_profile_is_off_by_default(monkeypatch):
    monkeypatch.delenv("SCORING_PROFILES", raising=False)
    assert scoring_profiles.active() == [] and not scoring_profiles.enabled("applicability_v1")
    pairs = paper11()
    manuscript_score(pairs)
    assert all("applicability" not in p["score_trace"] for p in pairs)
    assert "not_applicable_for_pair" not in v7_scan.check_rules_for_report()


def test_every_cell_has_only_a_source_the_owner_gave():
    roles = applicability.ABSTRACT_WITH + ("abstract", "body")
    for a in roles:
        for b in roles:
            listed = applicability.entry_for(a, b) or {}
            for part, cell in applicability.cells_for(a, b)["cells"].items():
                if part in listed:
                    assert cell["source"] in ALLOWED_SOURCES
                else:
                    assert cell["source"] == applicability.DESIGN


def counted(a, b):
    return {applicability.PART_LABEL[p] for p, c in applicability.cells_for(a, b)["cells"].items() if c["counts"]}


@pytest.mark.parametrize("roles, parts", [
    (("objectives", "methodology"), {"Operational"}),                          # can the methods answer the aims
    (("methodology", "methodology"), {"Operational", "Evidence"}),             # design against implementation
    (("methodology", "results"), {"Operational", "Evidence"}),
    (("methodology", "discussion"), {"Operational", "Evidence"}),
    (("methodology", "conclusion"), {"Logical", "Evidence"}),
    (("results", "discussion"), {"Logical", "Evidence"}),
    (("results", "conclusion"), {"Logical", "Evidence"}),
    (("results", "recommendations"), {"Logical", "Evidence"}),
    (("discussion", "conclusion"), {"Logical", "Evidence"}),
    (("conclusion", "conclusion"), {"Logical"}),
    (("introduction", "objectives"), {"Context"}),                             # do the aims respond to the problem
    (("introduction", "conclusion"), {"Context"}),
    (("objectives", "conclusion"), {"Context"}),
    (("objectives", "results"), {"Context"}),
    (("discussion", "literature"), {"Logical"}),
    (("literature", "results"), set()),
    (("introduction", "methodology"), set()),
    (("literature", "methodology"), set()),
    (("abstract", "introduction"), set()),
    (("abstract", "methodology"), {"Operational", "Evidence"}),
    (("abstract", "results"), {"Logical", "Evidence"}),
    (("abstract", "conclusion"), {"Context", "Logical", "Evidence"}),
    (("abstract", "objectives"), {"Context"}),
    (("body", "results"), {"Context", "Evidence"}),                            # unrecognised: same study, same figures
    (("body", "methodology"), {"Context", "Evidence"}),
])
def test_each_relationship_gets_only_its_own_parts(roles, parts):
    assert counted(*roles) == parts and counted(*roles[::-1]) == parts


def test_a_pair_with_no_recognised_section_never_counts_all_four():
    for roles in (("body", "body"), (None, None), ("body", None)):   # never all four: its purpose cannot be told
        assert applicability.cells_for(*roles)["status"] == "unreviewed"
        assert counted(*roles) == {"Context", "Evidence"}
    assert applicability.cells_for("objectives", "results")["status"] == "design"


def test_the_four_parts_have_their_own_pair_sets_and_irrelevant_pairs_do_not_move_a_score(on):
    def pairs(grade):
        out = []
        for order, (a, b) in enumerate((("objectives", "methodology"), ("results", "discussion"), ("literature", "results")), 1):
            out.append(dict(one_pair(a, b, "claim_support" if order == 2 else "none", grade if order == 2 else "None", weak="claim_support"),
                            order=order))
        return out

    flow = pairs("Critical")
    _, breakdown = manuscript_score(flow)
    names = ("context_alignment", "operational_alignment", "logical_support", "evidence_consistency")
    sets = {name: tuple(p["order"] for p in flow if p["score_trace"]["checks"][name]["counted"]) for name in names}
    assert sets == {"context_alignment": (), "operational_alignment": (1,), "logical_support": (2,), "evidence_consistency": (2,)}
    assert [breakdown[n]["score"] for n in names] == ["N/A", 100, 0, 100]
    assert [d["order"] for d in breakdown["logical_support"]["deductions"]] == [2]


def test_the_review_is_told_which_parts_apply_only_when_the_profile_is_on(monkeypatch):
    from services import v7_explain
    token = v7_explain.SECTION_ROLES.set({"Aims": "objectives", "How": "methodology"})
    try:
        monkeypatch.setenv("SCORING_PROFILES", "")
        plain = v7_explain._pair_view("Aims", "a", "How", "b", False)["view_note"]
        scores = dict.fromkeys(("overall_coherence", "objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support"), 0.5)
        key = v7_explain.pair_cache_key("Aims", "a", "How", "b", scores, False)
        monkeypatch.setenv("SCORING_PROFILES", "applicability_v1")
        note = v7_explain._pair_view("Aims", "a", "How", "b", False)["view_note"]
        assert "check only" not in plain and note.startswith(plain)
        assert '"methodology_fit"' in note and '"context_alignment"' not in note
        assert '"claim_support"' not in note and '"numeric_consistency"' not in note
        assert '"numeric_consistency"' not in v7_explain._pair_view("Aims", "a", "How", "b", False, True)["view_note"]
        assert v7_explain.pair_cache_key("Aims", "a", "How", "b", scores, False) != key
    finally:
        v7_explain.SECTION_ROLES.reset(token)


@pytest.mark.parametrize("template", [None, ["Objectives of the Study", "Research Methodology", "Results and Discussion"]])
def test_the_same_parts_apply_with_and_without_a_template(template):
    from services.parser import ManuscriptParserService
    text = ("CHAPTER I\nObjectives of the Study\nThe study aims to determine reading speed.\n\n"
            "CHAPTER III\nResearch Methodology\nForty pupils were observed.\n\n"
            "CHAPTER IV\nResults and Discussion\nSpeed rose.\n")
    parsed = ManuscriptParserService.parse_for_scan(text, template)
    roles = [parsed["section_roles"][name] for name in parsed["parsed_sections"]]
    assert roles == ["objectives", "methodology", "results"]
    assert [counted(a, b) for a, b in ((roles[0], roles[1]), (roles[1], roles[2]), (roles[0], roles[2]))] == [
        {"Operational"}, {"Operational", "Evidence"}, {"Context"}]


def test_trace_says_sources_back_the_definition_and_role_sets_are_design_choices():
    report = applicability.cells_for("methodology", "results")
    assert "does not mean" in report["note"] and "design choice, pending expert validation" in report["note"]
    assert report["cells"]["methodology_fit"]["rule_basis"] == applicability.DESIGN
    assert report["cells"]["claim_support"]["rule_basis"] == applicability.DESIGN
    assert report["cells"]["methodology_fit"]["source"] == applicability.JBI_3_5


def test_a_part_that_does_not_apply_is_left_out_of_the_denominator_and_never_a_pass(on, monkeypatch):
    pairs = paper11()
    _, on_breakdown = manuscript_score(pairs)
    monkeypatch.delenv("SCORING_PROFILES")
    _, off_breakdown = manuscript_score(paper11())
    for p in pairs:
        report = p["score_trace"]["applicability"]
        for label, key in (("Context", "context_alignment"), ("Operational", "operational_alignment"), ("Logical", "logical_support"),
                           ("Evidence", "evidence_consistency")):
            entry = p["score_trace"]["checks"][key]
            if label in report["not_applicable"] and entry["rule"] == "not_applicable_for_pair":
                assert entry["status"] == "not_applicable" and entry["credit"] is None and entry["counted"] is False
    for name in CATEGORY.values():   # fewer or equal checks counted: a part that does not apply leaves the denominator
        assert on_breakdown[name]["items"] <= off_breakdown[name]["items"]
    # a not-applicable part is never in "passed"
    for name, entry in on_breakdown.items():
        counted = sum(1 for p in pairs if p["score_trace"]["checks"][name]["counted"])
        assert entry["pairs"] <= counted


def one_pair(role_a, role_b, failed, grade="Critical", weak="methodology_fit"):
    scores = {k: 0.9 for k in ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")}
    scores.update(overall_coherence=0.3, pair_weight=1.0)
    scores[weak] = 0.2
    return {"order": 1, "section_a": role_a, "section_b": role_b, "roles": {"section_a": role_a, "section_b": role_b},
            "scores": scores, "numeric_applicable": True, "figures_in_sections": True, "severity": grade, "failed_dimension": failed,
            "explanation": {"severity": grade, "failed_dimension": failed}}


def test_break_objectives_methodology_only_operational_drops(on):
    pair = one_pair("objectives", "methodology", "methodology_fit")
    manuscript_score([pair])
    checks = pair["score_trace"]["checks"]
    assert checks["operational_alignment"]["credit"] == 0.0 and checks["operational_alignment"]["counted"]
    for other in ("context_alignment", "evidence_consistency", "logical_support"):
        assert checks[other]["rule"] == "not_applicable_for_pair" and not checks[other]["counted"]


def test_break_results_conclusion_only_logical_drops(on):
    pair = one_pair("results", "conclusion", "claim_support", weak="claim_support")
    manuscript_score([pair])
    checks = pair["score_trace"]["checks"]
    assert checks["logical_support"]["credit"] == 0.0 and checks["logical_support"]["counted"]
    assert checks["evidence_consistency"]["credit"] == 1.0
    for other in ("context_alignment", "operational_alignment"):
        assert checks[other]["rule"] == "not_applicable_for_pair" and not checks[other]["counted"]


def test_methods_results_sample_size_mismatch_drops_evidence_on_a_sourced_pair(on):
    body = " The study followed learners over one semester in two schools and recorded their essays each week."
    sections = [{"name": "methodology", "text": "The study used a survey of 120 respondents." + body * 3, "role": "methodology"},
                {"name": "results", "text": "A total of 150 respondents answered the survey." + body * 3, "role": "results"}]
    scores = {k: 0.9 for k in ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")}
    scores.update(overall_coherence=0.9, pair_weight=1.0)
    flow = v7_scan.assemble_flow(sections, [{"index_a": 0, "index_b": 1, "scores": scores}])
    v7_scan.apply_figure_conflicts(flow, sections)
    with_roles(flow, sections)
    pair = flow[0]
    pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    manuscript_score(flow)
    checks = pair["score_trace"]["checks"]
    assert pair["score_trace"]["applicability"]["status"] == "sourced"
    assert checks["evidence_consistency"]["rule"] == "contradiction" and checks["evidence_consistency"]["counted"]
    assert checks["evidence_consistency"]["credit"] < 1
    assert checks["operational_alignment"]["credit"] == 1.0
    for other in ("context_alignment", "logical_support"):
        assert checks[other]["rule"] == "not_applicable_for_pair" and not checks[other]["counted"]


def test_a_quoted_problem_in_a_part_that_does_not_apply_still_counts(on):
    pair = one_pair("objectives", "methodology", "claim_support", grade="Moderate", weak="claim_support")   # Logical is N/A here
    manuscript_score([pair])
    entry = pair["score_trace"]["checks"]["logical_support"]
    assert entry["rule"] == "contradiction" and entry["counted"]


def test_whole_paper_rule_and_duplicate_quote_rule_are_kept(on):
    base = {"roles": {"section_a": "objectives", "section_b": "methodology"}, "section_a": "o", "section_b": "m",
            "scores": {"objectives_alignment": 0.9, "methodology_fit": 0.9, "numeric_consistency": 0.9, "claim_support": 0.9,
                       "overall_coherence": 0.9, "pair_weight": 1.0}, "numeric_applicable": True, "figures_in_sections": True}
    whole = dict(base, order=1, found_by_full_check=True, severity="Moderate", failed_dimension="claim_support",
                 explanation={"severity": "Moderate", "failed_dimension": "claim_support"})
    manuscript_score([whole])
    checks = whole["score_trace"]["checks"]
    assert checks["logical_support"]["rule"] == "contradiction"                       # its own category counts although the table says no
    assert checks["operational_alignment"]["rule"] == "whole_paper_other_category"    # the whole-paper rule, not the table's rule
    dup_a = dict(base, order=2, severity="Moderate", failed_dimension="methodology_fit", issue_shown_elsewhere=True,
                 explanation={"severity": "Moderate", "failed_dimension": "methodology_fit"})
    manuscript_score([dup_a])
    assert dup_a["score_trace"]["checks"]["operational_alignment"]["rule"] == "same_issue"


def test_profile_on_changes_the_characterization_paper_only_through_the_table(on, monkeypatch):
    sections, _, _, flow, score_on, _ = run_current_pipeline()
    with_roles(flow, sections)
    score_on, breakdown_on = manuscript_score(flow)
    monkeypatch.delenv("SCORING_PROFILES")
    _, _, _, flow_off, score_off, breakdown_off = run_current_pipeline()
    unreviewed = [p for p in flow if p["score_trace"]["applicability"]["status"] == "unreviewed"]
    for p in unreviewed:   # unreviewed pairs are counted exactly as today
        off = next(q for q in flow_off if q["order"] == p["order"])
        assert {k: (e["status"], e["rule"], e["credit"]) for k, e in p["score_trace"]["checks"].items()} == \
               {k: (e["status"], e["rule"], e["credit"]) for k, e in off["score_trace"]["checks"].items()}
    assert score_on is not None and score_off is not None


def test_check_count_sits_beside_each_area_score(on, monkeypatch):
    _, breakdown = manuscript_score(paper11())
    for entry in breakdown.values():
        assert entry["applicability"]["checks_counted"] == entry["items"]
    assert breakdown["operational_alignment"]["applicability"]["pairs_not_applicable"] > 0
    monkeypatch.delenv("SCORING_PROFILES")
    _, off = manuscript_score(paper11())
    assert all("applicability" not in entry for entry in off.values())


# ---------------------------------------------------------------- one list per part
def test_the_four_parts_have_four_different_pair_lists_and_every_entry_says_why():
    lists = applicability.PAIR_LISTS
    assert set(lists) == set(applicability.PARTS)
    keys = [frozenset(entries) for entries in lists.values()]
    assert len(set(keys)) == 4
    for entries in lists.values():
        assert entries and all(why.strip() for why in entries.values())
    assert not frozenset.intersection(*keys)                      # no pair is on all four lists


def test_no_pair_is_judged_in_more_than_the_parts_that_list_it():
    roles = ("introduction", "objectives", "literature", "methodology", "results", "discussion", "conclusion", "recommendations")
    for a in roles:
        for b in roles:
            assert len(applicability.parts_for(a, b)) <= 2
            assert len(applicability.parts_for("abstract", b)) <= 3


def test_pairs_are_generated_from_the_lists(monkeypatch):
    from services import evidence
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,evidence_v1")
    assert evidence.justified("introduction", "objectives") and evidence.justified("results", "recommendations")
    assert evidence.justified("conclusion", "conclusion")
    assert not evidence.justified("methodology", "methodology")    # counted from the whole-paper check, not paired one by one
    assert not evidence.justified("literature", "results") and not evidence.justified("abstract", "results")   # off the list / held


def test_a_confirmed_figure_conflict_between_method_sections_counts_only_in_evidence(on):
    pair = dict(one_pair("methodology", "methodology", "numeric_consistency", grade="Moderate", weak="numeric_consistency"),
                found_by_full_check=True)
    _, breakdown = manuscript_score([pair])
    checks = pair["score_trace"]["checks"]
    assert checks["evidence_consistency"]["counted"] and checks["evidence_consistency"]["credit"] < 1
    for other in ("context_alignment", "operational_alignment", "logical_support"):
        assert not checks[other]["counted"] and breakdown[other]["score"] == "N/A"
