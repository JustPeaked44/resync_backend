"""The tuning harness (scripts/tuning_harness): data, split, statistics and the expert-rating hook. No model is run here."""
import re
from pathlib import Path

import pytest

from scripts.tuning_harness import data, expert_ratings, stats


def test_cases_are_every_pair_type_and_position_plus_clean_copies():
    cases = data.build_cases()
    defects = [c for c in cases if not c["clean"]]
    assert len(data.PAIRS) == 14 and len(defects) == 14 * 3 * 3 and sum(c["clean"] for c in cases) == 28
    assert len({c["id"] for c in cases}) == len(cases)
    assert {(c["type"], c["position"]) for c in defects} == {(t, p) for t in data.TYPES for p in data.POSITIONS}
    assert data.build_cases() == cases                           # fixed seed: the same cases every time


def test_each_defect_is_inserted_in_the_second_section_at_its_position_and_only_there():
    for case in data.build_cases():
        if case["clean"]:
            assert case["sections"] == case["clean_sections"]
            continue
        first, second = case["sections"]
        assert first == case["clean_sections"][0]
        assert case["inserted"] in second["text"] and case["inserted"] not in case["clean_sections"][1]["text"]
        before = second["text"].index(case["inserted"])
        total = len(second["text"])
        if case["position"] == "start":
            assert before == 0
        elif case["position"] == "end":
            assert second["text"].endswith(case["inserted"])
        else:
            assert 0.3 * total < before < 0.7 * total


def test_numeric_defect_changes_a_figure_the_other_section_states():
    case = next(c for c in data.build_cases() if c["id"] == "numeric-middle-methodology-results")
    assert "120 respondents" in case["sections"][0]["text"] and "150 respondents" in case["sections"][1]["text"]
    assert "120 respondents" in case["clean_sections"][0]["text"] and "150" not in case["clean_sections"][1]["text"]


def test_split_is_fixed_disjoint_and_covers_everything():
    cases = data.build_cases()
    a, b = data.split(cases), data.split(cases)
    assert a == b
    assert not set(a["tuning"]) & set(a["held_out"]) and set(a["tuning"]) | set(a["held_out"]) == {c["id"] for c in cases}
    clean = {c["id"] for c in cases if c["clean"]}
    assert set(a["tuning"]) & clean and set(a["held_out"]) & clean                       # both sets hold clean copies
    assert data.split(cases, seed=1) != a                                                # the seed matters


def test_thresholds_are_written_in_the_script_before_any_run():
    source = (Path(__file__).parent.parent / "scripts" / "tuning_harness" / "harness.py").read_text(encoding="utf-8")
    assert re.search(r"^DROP_THRESHOLD = 0\.05\b", source, re.M) and re.search(r"^FLAG_THRESHOLD = 0\.50\b", source, re.M)
    assert "untuned" in next(line for line in source.splitlines() if line.startswith("DROP_THRESHOLD ="))


def test_bootstrap_interval_is_fixed_and_contains_the_rate():
    flags = [True] * 30 + [False] * 10
    low, high = stats.bootstrap_ci(flags)
    assert low <= 0.75 <= high and (low, high) == stats.bootstrap_ci(flags)
    assert stats.bootstrap_ci([]) == (None, None)


def test_spearman_and_qwk():
    assert stats.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert stats.spearman([1, 2, 3, 4], [40, 30, 20, 10]) == pytest.approx(-1.0)
    assert stats.spearman([1, 2], [1, 2]) is None
    assert stats.qwk([1, 2, 3, 4], [1, 2, 3, 4]) == pytest.approx(1.0)
    assert stats.qwk([1, 2, 3, 4], [4, 3, 2, 1]) < 0
    assert stats.qwk([1, 1, 1], [1, 1, 1]) is None


def test_expert_hook_skips_without_a_csv_and_reports_with_one(tmp_path, capsys):
    out = expert_ratings.run(str(tmp_path / "missing.csv"), str(tmp_path / "s.json"))
    assert out["skipped"] and "skipped" in capsys.readouterr().out
    (tmp_path / "r.csv").write_text("paper_id,sub_part,rating\n" + "\n".join(f"p{i},Context,{i % 4 + 1}" for i in range(8)), encoding="utf-8")
    (tmp_path / "s.json").write_text('{' + ",".join(f'"p{i}": {{"Context": {(i % 4) * 20 + 10}}}' for i in range(8)) + '}', encoding="utf-8")
    out = expert_ratings.run(str(tmp_path / "r.csv"), str(tmp_path / "s.json"))
    assert not out["skipped"] and out["items"] == 8 and out["spearman"] == pytest.approx(1.0) and out["qwk"] == pytest.approx(1.0)


def test_labelled_pairs_are_balanced_consistent_with_their_key_and_hide_the_answer():
    from collections import Counter
    from scripts.tuning_harness import labelled_pairs as lp
    pairs = lp.build_pairs()
    defects = [p for p in pairs if p["contradiction"]]
    assert len(pairs) == 40 and len(defects) == 20 and lp.build_pairs() == pairs
    assert Counter(p["type"] for p in defects) == {"explicit": 7, "incompatible": 7, "one_step": 6}
    assert sorted(Counter(p["position"] for p in defects).values()) == [6, 7, 7]
    for group in (defects, [p for p in pairs if not p["contradiction"]]):
        assert {(p["section_a"], p["section_b"]) for p in group} == set(data.PAIRS)          # every cross pair in both groups
    assert len({(p["paper"], p["section_a"], p["section_b"]) for p in pairs}) == 40          # no pair of a paper twice
    for p in defects:
        assert p["inserted"] in p["text_b"] and p["conflicts_with"] in p["text_a"] and p["conflicts_with"] not in p["text_b"]
        assert bool(lp.NEGATION.search(p["inserted"])) == (p["type"] == "explicit"), p["inserted"]
    ids = [p["pair_id"] for p in pairs]
    assert len(set(ids)) == 40 and all(len(i) == 4 and set(i) <= set(lp.CODE_LETTERS) for i in ids)
    assert ids != sorted(ids) and sum(p["contradiction"] for p in pairs[:20]) not in (0, 20)   # codes and order say nothing


def test_label_agreement_keeps_only_pairs_both_labellers_match_the_key_on(tmp_path):
    from scripts.tuning_harness import label_agreement as la
    key = {"BBBB": "yes", "CCCC": "no", "DDDD": "yes", "FFFF": "no", "GGGG": "yes"}
    first = {"BBBB": "yes", "CCCC": "no", "DDDD": "no", "FFFF": "yes", "GGGG": "unsure"}
    second = {"BBBB": "yes", "CCCC": "no", "DDDD": "yes", "FFFF": "yes", "GGGG": "yes"}
    out = la.compare(key, first, second)
    assert (out["between"], out["first_with_key"], out["second_with_key"], out["kept"]) == (3, 2, 4, ["BBBB", "CCCC"])
    assert {r["pair_id"]: r["reason"] for r in out["rows"] if r["status"] == "arguable"} == {
        "DDDD": "the labellers disagree", "FFFF": "both labellers disagree with the key", "GGGG": "a labeller is unsure"}
    (tmp_path / "excel.csv").write_bytes("pair_id;section_a_text;section_b_text;label\r\nBBBB;a;b;Yes.\r\nCCCC;a;b;n\r\n".encode("cp1252"))
    assert la.read_labels(str(tmp_path / "excel.csv"), ["BBBB", "CCCC"]) == {"BBBB": "yes", "CCCC": "no"}
    (tmp_path / "blank.csv").write_text("pair_id,label\nBBBB,\nCCCC,no\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="BBBB"):
        la.read_labels(str(tmp_path / "blank.csv"), ["BBBB", "CCCC"])
    with pytest.raises(SystemExit, match="do not match"):
        la.read_labels(str(tmp_path / "blank.csv"), ["BBBB"])
    assert la.request_count({"a": 12, "b": 12, "c": 12, "d": 4}) == {"first_pass": 42, "second_review_at_most": 28, "total_at_most": 70}


def test_experiment_key_comes_only_from_its_own_file(tmp_path, monkeypatch):
    import os
    from scripts.tuning_harness import experiment_key as ek
    for name in ("GEMINI_API_KEY", *ek.OTHER_KEY_VARIABLES):
        monkeypatch.setenv(name, "the-apps-key")
    with pytest.raises(SystemExit, match="missing"):
        ek.use_experiment_key(str(tmp_path / ".env.experiment"))
    (tmp_path / ".env.experiment").write_text("GEMINI_API_KEY=the-apps-key\n", encoding="utf-8")   # the wrong variable name
    with pytest.raises(SystemExit, match="no value"):
        ek.use_experiment_key(str(tmp_path / ".env.experiment"))
    assert os.environ["GEMINI_API_KEY"] == "the-apps-key"   # nothing was changed by the two refusals
    (tmp_path / ".env.experiment").write_text('GEMINI_API_KEY_EXPERIMENT="separate"\n', encoding="utf-8")
    ek.use_experiment_key(str(tmp_path / ".env.experiment"))
    from services import gemini
    assert gemini._configured_keys() == ["separate"]
