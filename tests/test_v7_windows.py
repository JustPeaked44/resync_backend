import re

import torch

from services import v7_logic
from services.v7_logic import head_window, tail_window

SCORES = {key: 0.9 for key in v7_logic.SCORE_KEYS}


def numbered(count):
    return " ".join(f"Sentence number {i} has exactly eight words in it." for i in range(1, count + 1))


def test_head_and_tail_windows_use_whole_sentences_from_the_right_end():
    text = numbered(60)
    head, tail = head_window(text, 40), tail_window(text, 40)
    assert head.startswith("Sentence number 1 ") and "number 60" not in head and head.endswith("in it.")
    assert tail.endswith("Sentence number 60 has exactly eight words in it.") and tail.startswith("Sentence number ")
    assert len(head.split()) <= 40 and len(tail.split()) <= 40


def test_short_sections_are_used_whole_and_a_huge_sentence_keeps_its_end():
    short = "One short section. It has two sentences."
    assert head_window(short) == short and tail_window(short) == short
    huge = " ".join(f"w{i}" for i in range(500)) + "."
    assert tail_window(huge, 50).split()[-1] == "w499." and len(tail_window(huge, 50).split()) == 50


def stub_model(monkeypatch, embedded=None):
    """Replaces the neural model: a text's encoding is its section number, so a pair rates lower the further apart it is."""
    embedded = embedded if embedded is not None else []

    def fake_embed(model, texts):
        embedded.append(list(texts))
        return torch.tensor([[float(re.search(r"S(\d+)", text).group(1)) if re.search(r"S(\d+)", text) else 0.0] for text in texts])

    def fake_scores(model, embed_a, embed_b):
        return [dict(SCORES, overall_coherence=0.9 - 0.1 * abs(float(a[0]) - float(b[0]))) for a, b in zip(embed_a, embed_b)]

    monkeypatch.setattr(v7_logic, "get_model", lambda: object())
    monkeypatch.setattr(v7_logic, "_embed", fake_embed)
    monkeypatch.setattr(v7_logic, "_score_embeddings", fake_scores)
    return embedded


def sections(roles):
    return [{"name": f"S{i}", "text": f"S{i} " + numbered(5), "role": role} for i, role in enumerate(roles)]






def test_the_lowest_setting_keeps_the_lowest_rated_pairs_overall_as_the_adviser_specified(monkeypatch):
    stub_model(monkeypatch)
    monkeypatch.setattr(v7_logic, "HOLISTIC_PAIR_LIMIT", 4)
    monkeypatch.setattr(v7_logic, "HOLISTIC_SELECTION", "lowest")
    kept = v7_logic.analyze_manuscript(sections(["objectives", "methodology", "methodology", "results", "conclusion"]))
    ratings = sorted(p["scores"]["overall_coherence"] for p in kept["pairs"])
    assert len(kept["pairs"]) == 4 and ratings == sorted(ratings)[:4] and max(ratings) <= 0.7 + 1e-9
    assert not any(p["adjacent"] for p in kept["pairs"])                     # neighbors rate higher, so none are kept






