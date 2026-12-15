"""Profile proof_v1: the review limit, advice that stays off the research problem, rejected quotes and the same-study check."""
from services import coverage, v7_explain, v7_scan


def test_only_the_lowest_rated_pairs_are_reviewed_and_added_pairs_are_kept(monkeypatch):
    monkeypatch.setattr(v7_scan, "REVIEW_PAIR_LIMIT", 20)
    pairs = [{"order": n, "scores": {"overall_coherence": n / 100}} for n in range(30)]
    pairs[29]["user_included"] = True
    kept = v7_scan.limit_reviews(pairs)
    assert len(kept) == v7_scan.REVIEW_PAIR_LIMIT and pairs[29] in kept and pairs[0] in kept
    assert sum(bool(p.get("not_selected")) for p in pairs) == 10 and pairs[28]["not_selected"]


def test_a_key_pair_keeps_its_place_whatever_the_model_says(monkeypatch):
    monkeypatch.setattr(v7_scan, "REVIEW_PAIR_LIMIT", 20)
    pairs = [{"order": n, "scores": {"overall_coherence": n / 100}} for n in range(30)]
    assert pairs[29] in v7_scan.limit_reviews(pairs, [pairs[29]])


def test_the_pairs_a_conclusion_rests_on_are_found_whatever_their_rating():
    sections = [{"text": "r" * 50}, {"text": "c" * 20}, {"text": "r" * 5}]
    roles = {"findings": "results", "conclusion": "conclusion", "table": "results"}
    pairs = [{"section_a": "table", "section_b": "conclusion", "index_a": 2, "index_b": 1, "scores": {"overall_coherence": 0.1}},
             {"section_a": "findings", "section_b": "conclusion", "index_a": 0, "index_b": 1, "scores": {"overall_coherence": 0.99}}]
    assert v7_scan.support_pairs(pairs, sections, roles) == [pairs[1]]


def test_held_pairings_do_not_take_places_under_the_limit(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,evidence_v1")
    roles = {"abstract": "abstract", "findings": "results", "conclusion": "conclusion"}
    held = {"section_a": "abstract", "section_b": "conclusion"}
    kept = {"section_a": "findings", "section_b": "conclusion"}
    assert v7_scan.countable([held, kept], roles) == [kept]


def test_the_reading_step_asks_for_the_studys_own_tools_only_under_the_strict_profile(monkeypatch):
    from services import full_check
    monkeypatch.setenv("SCORING_PROFILES", "")
    assert full_check._fact_prompt(full_check.FACT_PROMPT) == full_check.FACT_PROMPT
    monkeypatch.setenv("SCORING_PROFILES", "proof_v1")
    for template in (full_check.FACT_PROMPT, full_check.FACT_PROMPT_MULTI):
        assert full_check.OWN_SYSTEM_NOTE in full_check._fact_prompt(template)


def test_advice_to_rewrite_the_research_problem_moves_to_the_conclusion():
    problem = "This study explores why patients adopt folk medicine."
    conclusion = "Humor significantly enhanced the attention of the students."
    pair = {"roles": {"section_a": "objectives", "section_b": "conclusion"}, "index_a": 0, "index_b": 1}
    explanation = {"reference_list": [{"section": "conclusion", "sentence": conclusion}], "highlighted_inconsistencies": []}
    rewrite = {"section": "statement", "original_sentence": problem, "kind": "edit", "recommended_revision": "This study explores humor."}
    card = v7_scan._off_the_aim(rewrite, pair, ("statement", "conclusion"), explanation, None)
    assert card["section"] == "conclusion" and card["original_sentence"] == conclusion and card["evidence_sentence"] == problem
    assert "Keep the research problem" in card["recommended_revision"] and "humor" not in card["recommended_revision"].lower()


def test_a_rejected_quote_is_kept_with_its_reason(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "proof_v1")
    raw = {"severity": "Moderate", "highlighted_inconsistencies": [
        {"section": "Conclusion", "quote": "Words that are nowhere.", "what": "w", "why": "y"}]}
    scores = {"overall_coherence": 0.2, "objectives_alignment": 0.2, "methodology_fit": 0.2, "numeric_consistency": 0.2, "claim_support": 0.2}
    out = v7_explain.normalize_explanation(raw, scores, "Objectives", "We study folk medicine.", "Conclusion", "Humor helps.")
    assert out["rejected_quotes"][0]["quote"] == "Words that are nowhere."
    assert out["unverified"][0]["quote"] == "Words that are nowhere."


def test_pairs_left_out_by_the_limit_do_not_make_an_area_unfinished(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1")
    roles = {"section_a": "results", "section_b": "conclusion"}
    names = {"section_a": "findings", "section_b": "conclusion"}
    flow = [{**names, "roles": roles, "scores": {"overall_coherence": 0.3}, "severity": "None"},
            {**names, "roles": roles, "scores": {"overall_coherence": 0.9}, "severity": None, "not_selected": True}]
    breakdown = {name: {"score": 100.0, "deductions": []} for name in coverage.NAMES.values()}
    status = {"area_review": {part: {"status": "ran", "comparisons": [{"verdict": "agree", **names}]} for part in coverage.NAMES}}
    out, _ = coverage.finalize(breakdown, flow, status)
    area = out["logical_support"]["coverage"]
    assert area["state"] == "checked" and "not reviewed" in area["note"]


def test_a_conflict_the_second_reading_rejects_is_listed_to_check_and_not_charged(monkeypatch):
    import asyncio
    from services import coverage, gemini, objective_check
    sections = [{"name": "network design", "text": "The system requires Android OS version 8.0 and above."},
                {"name": "finding sheet", "text": "The device must run Android 7.0 or later."}]
    answers = [{"comparisons": [{"verdict": "conflict", "what": "Android version", "severity": "Moderate",
                                 "quote_a": sections[0]["text"], "quote_b": sections[1]["text"]}]},
               {"items": [{"number": 1, "genuine": False}]}]

    async def ask(prompt):
        return answers.pop(0)
    monkeypatch.setattr(objective_check, "_ask", ask)
    monkeypatch.setattr(gemini, "_configured_keys", lambda: ["key"])
    monkeypatch.setattr(coverage, "sections_for", lambda *a: [0, 1])
    result = asyncio.run(coverage._review_area("numeric_consistency", sections, {}))
    assert result["comparisons"] == [] and len(result["disputed"]) == 1

    held = coverage.disputed_to_check([("numeric_consistency", c) for c in result["disputed"]] * 2, [], sections)
    assert len(held) == 1 and "8.0" in held[0]["what"] and "7.0" in held[0]["what"]
    charged = [{"explanation": {"highlighted_inconsistencies": [{"quote": sections[1]["text"]}]}}]
    monkeypatch.setenv("SCORING_PROFILES", "")
    assert coverage.disputed_to_check([("numeric_consistency", result["disputed"][0])], charged, sections) == []


def test_different_minimum_versions_are_one_finding_with_every_value():
    sections = [{"name": "network design", "text": "The researchers chose Android OS, version 8.0 and above. It needs Android 9+ or iOS 13+."},
                {"name": "finding sheet", "text": "The device must run Android 7.0 (Nougat) or later."},
                {"name": "related literature", "text": "Their app requires Android 5.0 or later."},
                {"name": "hardware", "text": "Phone | Android 4.0 or later\nIt was tested on Android 13."}]
    flow = []
    v7_scan.apply_version_conflicts(flow, sections, {})
    assert len(flow) == 1
    explanation = flow[0]["explanation"]
    why = explanation["recommendations"][0]["issue"]
    assert all(value in why for value in ("7 in", "8 in", "9 in")) and "5 in" not in why and "iOS" not in why
    assert explanation["severity"] == "Moderate" and explanation["failed_dimension"] == "numeric_consistency"
    assert len(explanation["highlighted_inconsistencies"]) == 2

    same = []
    v7_scan.apply_version_conflicts(same, [sections[1], {"name": "network design", "text": "It needs Android 7 and above."}], {})
    assert same == []


def test_review_places_are_shared_between_the_categories(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1")
    monkeypatch.setattr(v7_scan, "REVIEW_PAIR_LIMIT", 2)
    roles = {"o": "objectives", "m": "methodology", "r": "results", "c": "conclusion"}

    def make(order, a, b, rating):
        return {"order": order, "section_a": a, "section_b": b, "scores": {"overall_coherence": rating}, "numeric_applicable": False}

    low = make(1, "o", "m", 0.1)          # Operational
    also_low = make(2, "o", "m", 0.2)     # Operational again
    logical = make(3, "r", "c", 0.9)      # Logical only
    chosen = v7_scan.limit_reviews([low, also_low, logical], roles=roles)
    assert logical in chosen and low in chosen and also_low["not_selected"]


def test_an_area_scores_only_from_its_own_pairings(monkeypatch):
    from services import coverage
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1")
    pair = {"order": 1, "section_a": "findings", "section_b": "conclusion", "severity": "None",
            "roles": {"section_a": "abstract", "section_b": "conclusion"}, "scores": {"overall_coherence": 0.5},
            "score_trace": {"checks": {name: {"rule": "pass_reviewed", "credit": 1.0, "counted": True} for name in coverage.NAMES.values()}}}

    def run(agreement_part):
        breakdown = {name: {"score": 100, "items": 0, "deductions": []} for name in coverage.NAMES.values()}
        compare = {"verdict": "agree", "section_a": "findings", "section_b": "conclusion", "quote_a": "x", "quote_b": "y"}
        areas = {part: {"status": "ran", "agree": 1, "comparisons": [compare] if part == agreement_part else []} for part in coverage.NAMES}
        return coverage._finalize_verified(breakdown, [pair], {"area_review": areas})[0]

    out = run("claim_support")
    logical, method = out[coverage.NAMES["claim_support"]], out[coverage.NAMES["methodology_fit"]]
    assert logical["score"] == 100 and logical["coverage"]["pairings"][0]["why"]
    # results with conclusion is not an Operational pairing: nothing to score there, and it is said as not applicable
    assert method["score"] == "N/A" and method["coverage"]["applicable"] is False and method["coverage"]["pairings"] == []


def test_evaluated_pairings_give_a_score_even_with_no_quoted_agreement(monkeypatch):
    from services import coverage
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1")
    pair = {"order": 1, "section_a": "findings", "section_b": "conclusion", "severity": "None",
            "roles": {"section_a": "abstract", "section_b": "conclusion"}, "scores": {"overall_coherence": 0.5},
            "score_trace": {"checks": {name: {"rule": "pass_reviewed", "credit": 1.0, "counted": True} for name in coverage.NAMES.values()}}}
    breakdown = {name: {"score": 100, "items": 1, "deductions": []} for name in coverage.NAMES.values()}
    areas = {part: {"status": "ran", "comparisons": []} for part in coverage.NAMES}
    out = coverage._finalize_verified(breakdown, [pair], {"area_review": areas})[0]
    logical = out[coverage.NAMES["claim_support"]]
    assert logical["score"] == 100 and logical["coverage"]["confidence"] == "checked" and logical["coverage"]["note"] == "No problem found in 1 evaluated pairing."
    # a failed extra check no longer takes the grade away: the area was evaluated from its own pairings
    areas["claim_support"] = {"status": "failed"}
    logical = coverage._finalize_verified({name: {"score": 100, "items": 1, "deductions": []} for name in coverage.NAMES.values()},
                                          [pair], {"area_review": areas})[0][coverage.NAMES["claim_support"]]
    assert logical["score"] == 100 and logical["coverage"]["confidence"] == "limited" and "did not finish" in logical["coverage"]["note"]


def test_the_pairs_reviewed_do_not_depend_on_the_model_rating(monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,evidence_v1,proof_v1")
    monkeypatch.setattr(v7_scan, "REVIEW_PAIR_LIMIT", 3)
    names = ["abstract", "objectives", "methodology", "results", "conclusion"]
    roles = {n: n for n in names}
    sections = [{"name": n, "text": "word " * 50} for n in names]

    def flow(rating):
        return [{"order": k, "index_a": i, "index_b": j, "section_a": names[i], "section_b": names[j],
                 "scores": {"overall_coherence": rating(k)}, "numeric_applicable": True}
                for k, (i, j) in enumerate(((i, j) for i in range(5) for j in range(i + 1, 5)), 1)]

    def chosen(rating):
        return [p["order"] for p in v7_scan.rule_selection(flow(rating), sections, roles)]

    assert chosen(lambda k: 0.99) == chosen(lambda k: k / 20) == chosen(lambda k: 1 - k / 20)


def test_the_abstract_pairs_are_held_only_without_the_strict_profile(monkeypatch):
    from services import evidence
    monkeypatch.setenv("SCORING_PROFILES", "evidence_v1")
    assert evidence.is_provisional("abstract", "methodology") and evidence.is_provisional("introduction", "conclusion")
    monkeypatch.setenv("SCORING_PROFILES", "evidence_v1,proof_v1")
    assert not evidence.is_provisional("abstract", "methodology") and not evidence.is_provisional("introduction", "conclusion")



def test_a_finding_with_no_fix_gets_a_written_sentence_that_is_checked(monkeypatch):
    import asyncio
    from services import fix_sentences, objective_check
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1")
    sections = [{"name": "introduction", "text": "Resync checks manuscripts for plagiarism and grammar."},
                {"name": "methodology", "text": "Resync compares each section with the others using language models."}]
    pair = {"order": 1, "index_a": 0, "index_b": 1, "section_a": "introduction", "section_b": "methodology", "severity": "Critical",
            "explanation": {"severity": "Critical", "failed_dimension": "methodology_fit", "recommendations": [], "reference_list": [],
                            "highlighted_inconsistencies": [
                                {"section": "introduction", "quote": sections[0]["text"], "what": "different aim", "why": "The aim differs."},
                                {"section": "methodology", "quote": sections[1]["text"], "what": "x", "why": "y"}]}}
    answers = iter([{"fixes": [{"id": 1, "revision": "Resync compares each section with the others for consistency."}]},
                    {"fixes": [{"id": 1, "revision": sections[1]["text"]}]}, {"fixes": [{"id": 1, "revision": "word " * 80}]}])

    async def ask(prompt):
        return next(answers)
    monkeypatch.setattr(objective_check, "_ask", ask)
    roles = {"introduction": "introduction", "methodology": "methodology"}
    assert asyncio.run(fix_sentences.write([pair], sections, roles)) == 1
    card = pair["explanation"]["recommendations"][0]
    assert card["section"] == "methodology" and card["kind"] == "edit" and card["original_sentence"] == sections[1]["text"]
    pair["explanation"]["recommendations"].clear()
    assert asyncio.run(fix_sentences.write([pair], sections, roles)) == 0     # the same sentence is not a fix
    assert asyncio.run(fix_sentences.write([pair], sections, roles)) == 0     # a long rewrite is not accepted


def test_an_area_that_did_not_finish_leaves_no_overall_score(monkeypatch):
    from services import coverage
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1")
    pair = {"order": 1, "section_a": "findings", "section_b": "conclusion", "severity": None,
            "roles": {"section_a": "abstract", "section_b": "conclusion"}, "scores": {"overall_coherence": 0.5}}
    breakdown = {name: {"score": 100, "items": 0, "deductions": []} for name in coverage.NAMES.values()}
    out, overall = coverage._finalize_verified(breakdown, [pair], {"area_review": {}})
    assert overall is None and all(entry["score"] == "N/A" for entry in out.values())



def _charged(order, **checks):
    """A pair whose checks already ran: {category: (grade, points)} are quoted problems."""
    trace = {name: {"status": "evaluated", "rule": "contradiction", "severity": grade, "counted": True, "category_points_lost": points}
             for name, (grade, points) in checks.items()}
    return {"order": order, "section_a": f"a{order}", "section_b": f"b{order}", "roles": {"section_a": "abstract", "section_b": "conclusion"},
            "scores": {"overall_coherence": 0.5}, "severity": "Critical", "score_trace": {"checks": trace}}


def test_the_overall_loses_every_point_found_once_per_pairing(monkeypatch):
    from services import coverage
    monkeypatch.setenv("SCORING_PROFILES", "applicability_v1,proof_v1,penalty_v1")
    breakdown = {name: {"score": 100, "items": 0, "deductions": []} for name in coverage.NAMES.values()}
    for name, points in zip(list(breakdown)[:2], (15.0, 5.0)):
        breakdown[name].update(score=100 - points, deductions=[{"points": points, "severity": "x"}])
    area = {part: {"status": "completed", "comparisons": []} for part in coverage.NAMES}
    # pair 1 is found under two categories (Critical and Moderate): charged once, at its worst grade. Pair 2 is a Moderate problem.
    flow = [_charged(1, context_alignment=("Critical", 15.0), logical_support=("Moderate", 5.0)),
            _charged(2, logical_support=("Moderate", 5.0))]
    out, overall = coverage._finalize_verified(breakdown, flow, {"area_review": area})
    assert overall == 80.0


def test_a_long_section_is_read_whole_and_a_cut_one_is_reported():
    from services import gemini
    text = "word " * 6000                                  # 30,000 characters: cut before 2026-12-13
    assert gemini.section_view(text) == text.strip()
    assert gemini.partly_read([{"name": "results", "text": text}]) == []
    assert "results" in gemini.partly_read([{"name": "results", "text": "word " * 20000}])[0]

