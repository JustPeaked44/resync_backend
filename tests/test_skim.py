"""Profile skim_v1 (OFF by default): windows of every section. A stub encoder is used, so these tests need no model."""
import inspect
import math

import pytest
import torch

from services import pairing, v7_logic

SHARED = ("SKIM_WINDOW_WORDS", "SKIM_STEP_WORDS", "SKIM_M", "SKIM_PERCENTILE", "SKIM_AGGREGATION", "SKIM_MAX_WINDOWS", "SKIM_TOKENS_PER_WORD")
FUNCTIONS = ("skim_enabled", "skim_window_words", "window_count", "window_ranges", "plan_step", "coverage", "percentile")


# ---- the two copies stay in sync
def test_pairing_and_worker_window_code_are_identical():
    for name in SHARED:
        assert getattr(pairing, name) == getattr(v7_logic, name), name
    for name in FUNCTIONS:
        assert inspect.getsource(getattr(pairing, name)) == inspect.getsource(getattr(v7_logic, name)), name


# ---- the window count formula N = ceil((L - w) / s) + 1
@pytest.mark.parametrize("module", [pairing, v7_logic])
def test_window_count_edges(module):
    w, s = 170, 85
    assert module.window_count(0, w, s) == 0
    assert module.window_count(100, w, s) == 1          # L < w: one window
    assert module.window_count(w, w, s) == 1            # L == w: one window
    assert module.window_count(w + 1, w, s) == 2        # L == w + 1: two windows
    assert module.window_count(w + s, w, s) == 2
    assert module.window_count(w + s + 1, w, s) == 3
    for length in (171, 300, 1000, 5001):
        assert module.window_count(length, w, s) == math.ceil((length - w) / s) + 1


def test_window_ranges_follow_the_count_and_end_at_the_end_of_the_section():
    w, s = 170, 85
    for length in (50, 170, 171, 300, 1000):
        ranges = pairing.window_ranges(length, w, s)
        assert len(ranges) <= pairing.window_count(length, w, s)
        assert ranges[0][0] == 0 and ranges[-1][1] == length
        assert all(end - start == min(w, length) for start, end in ranges)
        assert pairing.coverage([length], [ranges]) == 1.0          # step below the window: every word is covered


# ---- the coverage metric: words covered by at least one scored window / total words
def test_coverage_metric():
    assert pairing.coverage([100, 100], [[(0, 50)], [(0, 100)]]) == 0.75
    assert pairing.coverage([100], [[(0, 50), (25, 75)]]) == 0.75     # overlap is counted once
    assert pairing.coverage([100], [[]]) == 0.0
    assert pairing.coverage([], []) == 0.0


def test_cap_widens_the_step_and_reports_it_never_silently():
    lengths = [1000, 1000]
    step, widened, over = pairing.plan_step(lengths, 170, 85, None)
    assert (step, widened, over) == (85, False, False)
    total = sum(pairing.window_count(n, 170, 85) for n in lengths)
    step, widened, over = pairing.plan_step(lengths, 170, 85, total - 1)
    assert widened and not over and step > 85
    assert sum(pairing.window_count(n, 170, step) for n in lengths) <= total - 1
    step, widened, over = pairing.plan_step(lengths, 170, 85, 1)        # impossible: every long section keeps a start and an end window
    assert widened and over


def test_percentile_is_the_weakest_link():
    assert pairing.percentile([0.9, 0.2, 0.8, 0.7], 0) == 0.2
    assert pairing.percentile([0.9], 10) == 0.9
    assert pairing.percentile([0.9, 0.2, 0.8, 0.7], 100) == 0.9
    assert 0.2 < pairing.percentile([0.9, 0.2, 0.8, 0.7], 10) < 0.7


def test_the_window_stays_within_the_models_tokens():
    assert v7_logic.skim_window_words(256) * v7_logic.SKIM_TOKENS_PER_WORD <= 256


# ---- a stub encoder: a window holding the marker is orthogonal to everything else
DIM = 8
MARK = "CONTRADICTION"


@pytest.fixture
def stub(monkeypatch):
    calls = {"embed": 0, "texts": 0}

    def fake_embed(model, texts):
        calls["embed"] += 1
        calls["texts"] += len(texts)
        rows = []
        for text in texts:
            v = torch.zeros(DIM)
            if MARK in text:
                v[1] = 1.0
            else:
                v[0] = 1.0
                v[2] = 0.01 * (len(text) % 7)
            rows.append(v)
        return torch.stack(rows)

    def fake_scores(model, a, b):
        cos = torch.nn.functional.cosine_similarity(a, b, dim=1)
        out = []
        for c in cos.tolist():
            overall = 0.9 if c > 0.5 else 0.2
            out.append({"objectives_alignment": overall, "methodology_fit": overall, "numeric_consistency": overall,
                        "claim_support": overall, "overall_coherence": overall, "pair_weight": 0.5})
        return out

    monkeypatch.setattr(v7_logic, "_embed", fake_embed)
    monkeypatch.setattr(v7_logic, "_score_embeddings", fake_scores)
    monkeypatch.setattr(v7_logic, "get_model", lambda: object())
    v7_logic._EMBED_CACHE.clear()
    return calls


def body(words, marker_at=None):
    sentences = [f"Sentence {n} describes the same routine in plain terms for the learners." for n in range(words // 11)]
    if marker_at is not None:
        sentences.insert(marker_at(len(sentences)), f"{MARK} the study did the opposite of what the aims say.")
    return " ".join(sentences)


POSITIONS = {"start": lambda n: 0, "middle": lambda n: n // 2, "end": lambda n: n}


def pair_score(first, second, monkeypatch, skim):
    if skim:
        monkeypatch.setenv("SCORING_PROFILES", "skim_v1")
    else:
        monkeypatch.delenv("SCORING_PROFILES", raising=False)
    sections = [{"name": "objectives", "text": first}, {"name": "methodology", "text": second}]
    result = v7_logic.analyze_manuscript(sections)
    return result["pairs"][0]["scores"]["overall_coherence"], result


def test_default_reads_only_the_start_and_skim_reads_the_middle_and_end_too(stub, monkeypatch):
    first = body(300)
    clean_default, _ = pair_score(first, body(900), monkeypatch, skim=False)
    seen = {}
    for name, where in POSITIONS.items():
        seen[name] = (pair_score(first, body(900, where), monkeypatch, skim=False)[0] < clean_default,
                      pair_score(first, body(900, where), monkeypatch, skim=True)[0] < clean_default)
    assert seen["start"][0] and not seen["middle"][0] and not seen["end"][0]     # the default misses the middle and the end
    assert seen["start"][1] and seen["middle"][1] and seen["end"][1]             # skim_v1 sees them (with this stub encoder)


def test_off_is_the_original_path_and_adds_nothing(stub, monkeypatch):
    score, result = pair_score(body(300), body(900), monkeypatch, skim=False)
    assert "skim" not in result and "skim" not in result["pairs"][0]


def test_on_reports_windows_coverage_and_the_weakest_window(stub, monkeypatch):
    _, result = pair_score(body(300), body(900, POSITIONS["middle"]), monkeypatch, skim=True)
    summary = result["skim"]
    assert summary["profile"] == "skim_v1" and 0 < summary["coverage"] <= 1 and summary["windows_scored"] == v7_logic.SKIM_M + 1
    assert MARK in result["pairs"][0]["skim"]["weakest_window"]["text_b"]


def test_a_hit_cap_widens_the_step_and_is_reported(stub, monkeypatch):
    monkeypatch.setattr(v7_logic, "SKIM_MAX_WINDOWS", 6)
    _, result = pair_score(body(300), body(900), monkeypatch, skim=True)
    summary = result["skim"]
    assert summary["step_widened"] and summary["step_words"] > summary["step_requested"]
    assert summary["windows_total"] <= 6 or summary["cap_cannot_be_met"]
    assert summary["coverage"] < 1


# ---- cache: unchanged text is not encoded again
def test_unchanged_text_hits_the_cache(stub, monkeypatch):
    model = object()
    v7_logic.CACHE_STATS.update(hits=0, misses=0)
    v7_logic._embed_cached(model, ["alpha window", "beta window"])
    assert stub["texts"] == 2 and v7_logic.CACHE_STATS == {"hits": 0, "misses": 2}
    v7_logic._embed_cached(model, ["alpha window", "beta window"])
    assert stub["texts"] == 2 and v7_logic.CACHE_STATS == {"hits": 2, "misses": 2}      # nothing encoded again
    v7_logic._embed_cached(model, ["alpha window", "gamma window"])
    assert stub["texts"] == 3                                                           # only the changed text is encoded
    monkeypatch.setattr(v7_logic, "SCORING_VERSION", "another-version")
    v7_logic._embed_cached(model, ["alpha window"])
    assert stub["texts"] == 4                                                           # a new SCORING_VERSION invalidates the cache


def test_a_window_is_embedded_once_however_many_pairs_use_it(stub, monkeypatch):
    monkeypatch.setenv("SCORING_PROFILES", "skim_v1")
    sections = [{"name": n, "text": body(400)} for n in ("abstract", "methodology", "results", "conclusion")]
    result = v7_logic.analyze_manuscript(sections)
    assert len(result["pairs"]) == 6
    assert stub["texts"] <= result["skim"]["windows_total"] + len(sections)             # each window once, plus one head window per section
