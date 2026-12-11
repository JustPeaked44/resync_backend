"""Profile numbers_v2 (OFF by default): quantity-matching number check."""
import copy
from pathlib import Path
import json

import pytest

from services import numbers_v2, v7_scan
from services.v7_scan import manuscript_score
from tests.test_characterization import load, run_current_pipeline

PAD = " The study followed learners over one semester in two schools and recorded their essays each week."
SCORES = {k: 0.9 for k in ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")}
SCORES.update(overall_coherence=0.9, pair_weight=1.0)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "numbers_v2")


def sec(name, text, role=None):
    return {"name": name, "text": text + PAD * 3, "role": role or name}


def scored(sections, head=0.9, severity_clean=True):
    """Runs the numeric path for a list of sections the way the pipeline does (model scores given, rules, then the score)."""
    scores = dict(SCORES, numeric_consistency=head)
    pairs = [{"index_a": i, "index_b": j, "scores": dict(scores)} for i in range(len(sections)) for j in range(i + 1, len(sections))]
    flow = v7_scan.assemble_flow(sections, pairs)
    roles = {s["name"]: s["role"] for s in sections}
    v7_scan.apply_figure_conflicts(flow, sections)
    v7_scan.apply_significance_conflicts(flow, sections)
    from services import scoring_profiles
    if scoring_profiles.enabled("numbers_v2"):
        numbers_v2.apply_numbers_v2(flow, sections, roles)
    for p in flow:
        p["roles"] = {"section_a": roles[p["section_a"]], "section_b": roles[p["section_b"]]}
        ex = p["explanation"]
        p["severity"] = ex["severity"] if ex else "None"
        p["failed_dimension"] = ex["failed_dimension"] if ex else "none"
    manuscript_score(flow)
    return flow


def numeric(pair):
    return pair["score_trace"]["checks"]["evidence_consistency"]


# ---- extraction and matching
def test_figures_are_read_as_value_unit_and_what():
    figs = numbers_v2.extract_figures("We surveyed 120 respondents. Scores rose by 18% after the programme (Reyes, 2019). See Table 3.")
    assert [(f["value"], f["unit"], f["what"]) for f in figs] == [(120.0, "count", "respondents"), (18.0, "percent", "")]


def test_figures_far_into_a_section_are_found():
    text = ("Filler sentence about the setting. " * 200) + "In the end 78% of the learners kept the habit."
    assert [f["value"] for f in numbers_v2.extract_figures(text)] == [78.0]


def test_same_quantity_needs_the_same_measured_noun_and_unit():
    a = numbers_v2.extract_figures("After the programme 78% of the learners kept the reading habit.")[0]
    b = numbers_v2.extract_figures("In total 78% of the learners kept the reading habit at home.")[0]
    c = numbers_v2.extract_figures("About 78% of the teachers kept the reading habit.")[0]
    assert a["what"] == "learners" and numbers_v2.same_quantity(a, b) and not numbers_v2.same_quantity(a, c)


def test_generic_words_never_count_as_shared():
    a = numbers_v2.extract_figures("Mean essay scores rose by 18% after the programme.")[0]
    b = numbers_v2.extract_figures("Mean essay scores rose by 25% after the programme.")[0]
    assert a["what"] == "" and not numbers_v2.same_quantity(a, b)          # nothing names what the figure measures: ambiguous
    r = numbers_v2.compare("Mean essay scores rose by 18% after the programme.", "Mean essay scores rose by 25% after the programme.",
                           "abstract", "results")
    assert r["state"] == "unverified" and r["findings"] == []                  # ambiguous: no pass, no penalty


# ---- unverified when nothing matches, unsupported numbers, totals, p-values
def test_unverified_when_no_quantity_matches():
    r = numbers_v2.compare("We surveyed 120 respondents.", "Absence fell by 7% during the holidays.", "methodology", "results", "methodology", "results")
    assert r["state"] == "unverified" and r["matches"] == 0 and r["findings"] == []


def test_matching_equal_quantities_pass_and_unequal_fail():
    ok = numbers_v2.compare("We surveyed 120 respondents.", "A total of 120 respondents answered.", "methodology", "results")
    bad = numbers_v2.compare("We surveyed 120 respondents.", "A total of 150 respondents answered.", "methodology", "results")
    assert ok["state"] == "matched" and bad["state"] == "mismatch"
    assert bad["findings"][0]["quote"] == "A total of 150 respondents answered."


def test_a_figure_neither_found_nor_derivable_gets_a_note_that_is_not_charged(on):
    r = numbers_v2.compare("Most learners kept the reading habit, 92% of them.", "Mean essay scores rose by 18% after the programme.",
                           "abstract", "results", "abstract", "results")
    assert r["state"] == "unverified" and r["findings"] == []
    assert [n["what"] for n in r["notes"]] == ["Not found in Results, please verify"] and "92%" in r["notes"][0]["why"]
    assert "design choice, pending expert validation" in r["notes"][0]["severity"]
    ok = numbers_v2.compare("Overall 78% of the learners kept the reading habit.", "In total 78% of the learners kept the reading habit.",
                            "conclusion", "results", "conclusion", "results")
    assert ok["state"] == "matched" and ok["notes"] == []


def test_a_note_never_changes_the_score(on, monkeypatch):
    sections = [sec("abstract", "Most learners kept the reading habit, 92% of them."), sec("results", "Attendance was 61% at the school fair.")]
    with_v2 = scored(sections)
    assert with_v2[0]["numbers_v2"]["notes"] and with_v2[0]["explanation"] is None
    assert numeric(with_v2[0])["rule"] == "unverified_numbers"                  # not counted; no penalty, no point


def test_derivable_figures_are_supported():
    results = "All 120 respondents returned it. Of the respondents, 72 were female and 48 were male. Half the sample was in school A."
    figs = numbers_v2.extract_figures(results)
    pct = numbers_v2.extract_figures("Of the respondents 60% were female.")[0]
    count = numbers_v2.extract_figures("About 60 respondents were in school A.")[0]
    assert numbers_v2.derivable(pct, results, figs)                               # 72 / 120 = 60%
    wrong = numbers_v2.extract_figures("Of the respondents 33% were female.")[0]
    assert not numbers_v2.derivable(wrong, results, figs)
    assert not numbers_v2.derivable(count, results, figs)                         # no percentage of the total in the results to derive it from


def test_internal_totals_and_p_value():
    sec_ = {"name": "results", "text": "Of the learners, 60% were male and 41% were female. The effect was significant (p = 0.088)."}
    kinds = {f["kind"] for f in numbers_v2.internal_findings(sec_)}
    assert kinds == {"percent_total", "p_value"}
    assert not numbers_v2.internal_findings({"name": "results", "text": "Of the learners, 60% were male and 40% were female."})
    counted = {"name": "results", "text": "In total 125 respondents took part. Of them 70 were male and 52 were female."}
    assert [f["kind"] for f in numbers_v2.internal_findings(counted)] == ["count_total"]


# ---- scoring behaviour
def test_unmatched_figures_are_unverified_not_credited(on, monkeypatch):
    sections = [sec("methodology", "We surveyed 120 respondents."), sec("results", "Absence fell by 7% during the holidays.")]
    flow = scored(sections)
    assert numeric(flow[0])["rule"] == "unverified_numbers" and numeric(flow[0])["counted"] is False
    monkeypatch.delenv("SCORING_PROFILES")
    default = scored(sections)
    assert numeric(default[0])["credit"] == 1.0 and numeric(default[0])["counted"]      # the default path gives the point


def test_random_numbers_earn_no_credit(on, monkeypatch):
    """Unrelated numbers dropped into Methods and Results: default credits them, numbers_v2 does not."""
    sections = [sec("methodology", "The tool had 14 items and took 33 minutes. Seven schools gave 250 forms."),
                sec("results", "Attendance was 61% and the room held 85 chairs. Ratings averaged 4.2 points.")]
    v2 = scored(sections)
    monkeypatch.delenv("SCORING_PROFILES")
    default = scored(sections)
    assert numeric(v2[0])["credit"] is None and numeric(v2[0])["counted"] is False
    assert numeric(default[0])["credit"] == 1.0


def test_planted_headcount_mismatch_is_caught_even_when_the_model_head_is_high(on):
    sections = [sec("methodology", "The study used a survey of 120 respondents."), sec("results", "A total of 150 respondents answered the survey.")]
    flow = scored(sections, head=0.99)
    assert numeric(flow[0])["rule"] == "contradiction" and numeric(flow[0])["credit"] < 1 and numeric(flow[0])["counted"]


def test_a_matched_quantity_keeps_the_default_path(on):
    sections = [sec("methodology", "The study used a survey of 120 respondents."), sec("results", "A total of 120 respondents answered the survey.")]
    flow = scored(sections, head=0.99)
    assert numeric(flow[0])["credit"] == 1.0 and numeric(flow[0])["counted"]


# ---- disagreement log
def test_disagreement_between_rule_and_head_is_logged_with_quotes(on, tmp_path):
    sections = [sec("methodology", "The study used a survey of 120 respondents."), sec("results", "A total of 150 respondents answered the survey.")]
    flow = scored(sections, head=0.99)
    path = tmp_path / "d.jsonl"
    assert numbers_v2.write_disagreement_log(flow, str(path), "x") == 1
    row = json.loads(path.read_text(encoding="utf-8"))
    assert row["rule_state"] == "mismatch" and any("150 respondents" in q for q in row["quotes"])
    assert numbers_v2.disagreement_rate(flow)["disagreements"] == 1


def test_default_characterization_is_untouched_by_the_profile_code():
    from tests.test_characterization import snapshot, GOLDEN
    assert json.loads(json.dumps(snapshot())) == json.loads(GOLDEN.read_text(encoding="utf-8"))


# ---- clean papers: consistent numbers, three layouts (tests/fixtures/clean_papers.json)
def clean_papers():
    return json.loads((Path(__file__).parent / "fixtures" / "clean_papers.json").read_text(encoding="utf-8"))["papers"]


def test_clean_papers_get_no_false_mismatch(on):
    for paper in clean_papers():
        flow = run_current_pipeline(paper)[3]
        found = [(f["kind"], f["what"]) for p in flow for f in p["numbers_v2"]["findings"]]
        assert not [kind for kind, _ in found if kind in ("mismatch", "percent_total", "count_total", "p_value")], (paper["title"], found)


def test_paper_a_percentages_worked_out_from_counts_are_supported(on):
    """Paper A's abstract says 60% female and 40% male, and the results give 72 and 48 of 120 respondents: supported, no note."""
    flow = run_current_pipeline(clean_papers()[0])[3]
    assert [f for p in flow for f in p["numbers_v2"]["findings"]] == []
    assert [n for p in flow for n in p["numbers_v2"]["notes"]] == []


# ---- means, SDs and "x out of y" scale values ----------------------------------------------------------------------------------

def _state(text_a, text_b):
    return numbers_v2.compare(text_a, text_b, "methodology", "results", "methodology", "results")


def test_means_sds_and_scale_values_are_extracted():
    figures = numbers_v2.extract_figures("The mean essay score of the learners was 3.45 out of 5 (SD = 0.62). "
                                         "Learners rated the feedback 4.2 out of 5.")
    assert [(f["unit"], f["value"], f["of"]) for f in figures] == [("sd", 0.62, None), ("mean", 3.45, 5.0), ("scale", 4.2, 5.0)]
    assert figures[1]["what"] == "essay" and figures[2]["what"] == "feedback"
    assert numbers_v2.extract_figures("The standard deviation of the essay marks was 1.10.")[0]["unit"] == "sd"
    assert [f["unit"] for f in numbers_v2.extract_figures("An average of 120 respondents attended.")] == ["count"]


@pytest.mark.parametrize("a, b", [
    ("The mean essay score of the learners was 3.45.", "The mean essay score of the learners was 2.10."),
    ("The essay marks of the learners had a standard deviation of 0.62.", "The essay marks of the learners had a standard deviation of 1.40."),
    ("Learners rated the written feedback 4.2 out of 5.", "Learners rated the written feedback 3.1 out of 5."),
])
def test_a_changed_mean_sd_or_scale_value_is_a_mismatch(a, b):
    result = _state(a, b)
    assert result["state"] == "mismatch" and result["findings"][0]["quote"] == b


@pytest.mark.parametrize("a, b", [
    ("The mean essay score of the learners was 3.45.", "The mean essay score of the learners was 3.45."),
    ("The mean essay score of the learners was 3.45.", "The mean essay score of the learners was 3.5."),   # rounded
    ("Learners rated the written feedback 4.2 out of 5.", "Learners rated the written feedback 4.2 out of 5."),
    ("Of the learners, 65% rated the feedback as useful.", "Of the learners, 65% rated the feedback as useful."),
])
def test_positive_control_the_same_value_in_both_sections_is_matched(a, b):
    result = _state(a, b)
    assert result["state"] == "matched" and not result["findings"]


@pytest.mark.parametrize("a, b", [
    ("The mean essay score of the learners before the programme was 2.10.", "The mean essay score of the learners after the programme was 3.45."),
    ("The mean essay score of the control group was 2.10.", "The mean essay score of the experimental group was 3.45."),
    ("The mean essay score of the learners was 3.45.", "The mean reading score of the learners was 2.10."),
    ("Learners rated the written feedback 4 out of 5.", "Learners rated the written feedback 7 out of 10."),
])
def test_different_measurements_are_not_matched(a, b):
    result = _state(a, b)
    assert result["state"] == "unverified" and not result["findings"]


def test_known_recall_limit_a_reworded_changed_percentage_is_not_matched():
    result = _state("Of the learners, 65% rated the feedback as useful.", "About 40% of the students found the comments helpful.")
    assert result["state"] == "unverified" and not result["findings"]


def _numeric_check(monkeypatch, text_a, text_b, head):
    """The numeric check of a methodology/results pair under numbers_v2, with the model heads fixed and no problem from the AI."""
    from services import v7_scan
    monkeypatch.setenv("SCORING_PROFILES", "numbers_v2")
    sections = [{"name": "methodology", "role": "methodology", "text": text_a}, {"name": "results", "role": "results", "text": text_b}]
    scores = dict({key: head for key in v7_scan.SCORE_KEYS}, pair_weight=1.0)
    flow = v7_scan.assemble_flow(sections, [{"index_a": 0, "index_b": 1, "scores": scores}])
    numbers_v2.apply_numbers_v2(flow, sections, {s["name"]: s["role"] for s in sections})
    flow[0]["severity"], flow[0]["failed_dimension"] = "None", "none"
    v7_scan.manuscript_score(flow)
    return flow[0]["score_trace"]["checks"]["evidence_consistency"]


CONTROLS = ["Of the learners, 65% rated the feedback as useful.", "The mean essay score of the learners was 3.45.",
            "Learners rated the written feedback 4.2 out of 5."]


@pytest.mark.parametrize("sentence", CONTROLS)
def test_positive_control_a_matched_quantity_with_a_passing_head_earns_the_point(monkeypatch, sentence):
    check = _numeric_check(monkeypatch, sentence, sentence, 0.65)   # about what the model gives ordinary good writing
    assert check["rule"] == "matched_quantity" and check["credit"] == 1.0 and check["counted"]


@pytest.mark.parametrize("sentence", CONTROLS)
@pytest.mark.parametrize("head, credit", [(0.4, 0.5), (0.2, 0.25), (0.1, 0.0)])
def test_a_rule_match_with_a_failing_head_does_not_earn_the_point(monkeypatch, sentence, head, credit):
    check = _numeric_check(monkeypatch, sentence, sentence, head)
    assert check["rule"] == "matched_quantity" and check["credit"] == credit < 1.0


def test_known_limit_a_matched_sample_size_alone_earns_the_whole_point(monkeypatch):
    """Documents current behaviour, which is not what one might want: the other figures stay unmatched and do not lower the credit."""
    first = "A total of 120 respondents took part. Of the learners, 65% rated the feedback as useful."
    second = "A total of 120 respondents took part. The mean essay score was 3.45."
    result = _state(first, second)
    assert result["state"] == "matched" and result["matches"] == 1
    assert _numeric_check(monkeypatch, first, second, 0.65)["credit"] == 1.0


def test_trace_says_what_share_of_the_figures_was_verified():
    first = "A total of 120 respondents took part. Of the learners, 65% rated the feedback as useful."
    second = "A total of 120 respondents took part. The mean essay score was 3.45."
    result = _state(first, second)
    assert (result["figures_extracted"], result["figures_verified"], result["verified"]) == (4, 2, "2 of 4 matched")
    changed = _state("Of the learners, 65% rated the feedback as useful.", "Of the learners, 40% rated the feedback as useful.")
    assert changed["verified"] == "0 of 2 matched"                       # compared, but the values differ
    assert _state("No figures here.", "Nor here.")["verified"] == "0 of 0 matched"
