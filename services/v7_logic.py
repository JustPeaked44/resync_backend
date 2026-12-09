"""v7 coherence scoring: occlusion masking for culprit sentences and a pair_weight-weighted manuscript score.

Imports torch, so it runs in the ML worker (local or Modal), never in the API process.
"""

import itertools
import os
from functools import lru_cache
from typing import Dict, List, Optional

import spacy
import torch

from services.v7_model import MultiHeadMiniLM_v7
from services.v7_scan import manuscript_score, numeric_applicable

V7_WEIGHTS_PATH = os.getenv("V7_WEIGHTS_PATH", "./models/v7_final_model.pt")
V7_BACKBONE = os.getenv("V7_BACKBONE", "./models/model_v5b")

CULPRIT_THRESHOLD = 0.65
MAX_CULPRITS = 3
MAX_SENTENCES = 40  # bounds masking passes per side, same shortcut as xai_utils
MAX_TOKENS = 256
BATCH_SIZE = 16
MIN_WORDS = 5
# The model reads about 256 tokens, which is a fraction of a real section. A link between two sections lives at their
# boundary, so each pair is rated on the END of the first section against the START of the next (not start vs start).
WINDOW_WORDS = 170
# Every pair worth judging goes on to the AI review: the cross-section pairs, the sections whose roles are supposed to agree wherever
# they sit (owner decision 2026-12-09: two sections that merely follow each other are no longer compared). Set HOLISTIC_PAIR_LIMIT to a
# number to keep only that many of the lowest-rated pairs (0 or unset: no limit).
HOLISTIC_PAIR_LIMIT = int(os.getenv("HOLISTIC_PAIR_LIMIT", "0")) or None
# "lowest" keeps the lowest-rated pairs overall; on real theses those are all pairs of sections about different topics
# (nothing to contradict), so the default "balanced" keeps the cross-chapter pairs that should agree.
HOLISTIC_SELECTION = os.getenv("HOLISTIC_SELECTION", "balanced")
# Section roles that are supposed to agree with each other even when they are far apart in the paper.
CROSS_ROLE_PAIRS = {frozenset(pair) for pair in (
    ("objectives", "methodology"), ("objectives", "results"), ("objectives", "discussion"), ("objectives", "conclusion"),
    ("methodology", "results"), ("methodology", "discussion"), ("methodology", "conclusion"),
    ("introduction", "conclusion"), ("abstract", "results"), ("abstract", "conclusion"),
    ("abstract", "methodology"), ("abstract", "objectives"))}

SCORE_KEYS = (
    "objectives_alignment", "methodology_fit", "numeric_consistency",
    "claim_support", "overall_coherence", "pair_weight",
)

_nlp = spacy.blank("en")
_nlp.add_pipe("sentencizer")


@lru_cache(maxsize=1)
def get_model() -> MultiHeadMiniLM_v7:
    if not os.path.exists(V7_WEIGHTS_PATH):
        raise FileNotFoundError(f"v7 weights not found at {V7_WEIGHTS_PATH}")
    model = MultiHeadMiniLM_v7(V7_BACKBONE)
    state = torch.load(V7_WEIGHTS_PATH, map_location="cpu", weights_only=True)
    if isinstance(state, dict):
        state = state.get("model_state_dict") or state.get("state_dict") or state
    model.load_state_dict(state)
    model.eval()
    return model


def _predict_batch(model: MultiHeadMiniLM_v7, texts_a: List[str], texts_b: List[str]) -> List[Dict[str, float]]:
    results: List[Dict[str, float]] = []
    for start in range(0, len(texts_a), BATCH_SIZE):
        a = model.tokenizer(texts_a[start:start + BATCH_SIZE], max_length=MAX_TOKENS,
                            truncation=True, padding=True, return_tensors="pt")
        b = model.tokenizer(texts_b[start:start + BATCH_SIZE], max_length=MAX_TOKENS,
                            truncation=True, padding=True, return_tensors="pt")
        with torch.no_grad():
            out = model(a["input_ids"], a["attention_mask"], b["input_ids"], b["attention_mask"])
        for i in range(out["overall_coherence"].shape[0]):
            results.append({key: float(out[key][i].item()) for key in SCORE_KEYS})
    return results


def predict_pair(text_a: str, text_b: str, model: Optional[MultiHeadMiniLM_v7] = None) -> Dict[str, float]:
    return _predict_batch(model or get_model(), [text_a], [text_b])[0]


def get_culprit_sentences(text_a: str, text_b: str, baseline: Optional[float] = None,
                          model: Optional[MultiHeadMiniLM_v7] = None) -> Dict[str, List[dict]]:
    """Occlusion loop: drop one sentence at a time and re-score the pair.

    A culprit is a sentence whose removal RAISES overall_coherence (it is dragging the pair down).
    Returns the top MAX_CULPRITS per side, largest gain first.
    """
    model = model or get_model()
    if baseline is None:
        baseline = predict_pair(text_a, text_b, model)["overall_coherence"]

    culprits: Dict[str, List[dict]] = {"a": [], "b": []}
    for side, text in (("a", text_a), ("b", text_b)):
        sentences = [s.text.strip() for s in _nlp(text).sents if s.text.strip()][:MAX_SENTENCES]
        if len(sentences) < 2:
            continue  # masking the only sentence leaves nothing to score
        masked = [" ".join(sentences[:i] + sentences[i + 1:]) for i in range(len(sentences))]
        if side == "a":
            scored = _predict_batch(model, masked, [text_b] * len(masked))
        else:
            scored = _predict_batch(model, [text_a] * len(masked), masked)
        deltas = [
            {"sentence": sentence, "delta": round(result["overall_coherence"] - baseline, 4)}
            for sentence, result in zip(sentences, scored)
        ]
        culprits[side] = sorted((d for d in deltas if d["delta"] > 0), key=lambda d: -d["delta"])[:MAX_CULPRITS]
    return culprits


def _sentences(text: str) -> List[str]:
    return [s.text.strip() for s in _nlp(text or "").sents if s.text.strip()]


def head_window(text: str, limit: int = WINDOW_WORDS) -> str:
    """The first sentences of a section, up to about `limit` words."""
    taken, count = [], 0
    for sentence in _sentences(text):
        words = len(sentence.split())
        if taken and count + words > limit:
            break
        taken.append(sentence)
        count += words
        if count >= limit:
            break
    return " ".join(taken)


def tail_window(text: str, limit: int = WINDOW_WORDS) -> str:
    """The last sentences of a section, up to about `limit` words, starting on a sentence boundary."""
    taken, count = [], 0
    for sentence in reversed(_sentences(text)):
        words = len(sentence.split())
        if taken and count + words > limit:
            break
        taken.insert(0, sentence)
        count += words
        if count >= limit:
            break
    words = " ".join(taken).split()
    return " ".join(words[-limit:]) if len(words) > limit else " ".join(taken)   # one huge sentence: keep its end


def calculate_manuscript_score(pair_scores: List[Dict[str, float]]) -> Optional[float]:
    """Model-based score: the calibrated average of the four dimensions over all pairs (0 to 100), minus a flat 10 once
    if any pair is a critical mismatch (overall rating below 0.40). None when nothing was scored."""
    if not pair_scores:
        return None
    return manuscript_score([{"scores": p, "numeric_applicable": True} for p in pair_scores])[0]


def _embed(model: MultiHeadMiniLM_v7, texts: List[str]) -> "torch.Tensor":
    """One encoding per text. The model encodes each side of a pair on its own, so a section is encoded once and reused
    in every pair it belongs to."""
    chunks = []
    for start in range(0, len(texts), BATCH_SIZE):
        batch = model.tokenizer(texts[start:start + BATCH_SIZE], max_length=MAX_TOKENS, truncation=True,
                                padding=True, return_tensors="pt")
        with torch.no_grad():
            output = model.backbone(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"])
            chunks.append(model.mean_pooling(output, batch["attention_mask"]))
    return torch.cat(chunks)


def _score_embeddings(model: MultiHeadMiniLM_v7, embed_a: "torch.Tensor", embed_b: "torch.Tensor") -> List[Dict[str, float]]:
    """The model's heads on pairs of encodings: the same numbers predict_pair gives, without re-encoding the text."""
    heads = {"objectives_alignment": model.head_obj, "methodology_fit": model.head_meth,
             "numeric_consistency": model.head_num, "claim_support": model.head_claim,
             "overall_coherence": model.head_overall, "pair_weight": model.head_weight}
    with torch.no_grad():
        shared = model.shared(torch.cat([embed_a, embed_b, torch.abs(embed_a - embed_b)], dim=1))
        outputs = {key: model.sigmoid(head(shared)).squeeze(-1) for key, head in heads.items()}
    return [{key: float(outputs[key][row]) for key in SCORE_KEYS} for row in range(embed_a.shape[0])]


def _select_pairs(items: List[tuple], sections: List[dict]) -> List[tuple]:
    """The (pair, scores) items to review: the cross-section pairs only, lowest-rated first; cut to HOLISTIC_PAIR_LIMIT only when
    that limit is set. A pair is a cross-section pair by its roles, so two role-matched sections that follow each other are kept; when
    no section has a role, every pair of sections that do not follow each other is kept; two sections that merely follow each other are
    dropped. A request for ONE pair (two sections) is always answered: the API uses it to rate a pair it chose itself."""
    lowest_first = lambda item: (item[1]["overall_coherence"], item[0])
    if len(sections) == 2:
        return sorted(items, key=lowest_first)
    role = lambda index: sections[index].get("role")
    if any(role(index) for index in range(len(sections))):
        keep = [item for item in items if frozenset((role(item[0][0]), role(item[0][1]))) in CROSS_ROLE_PAIRS]
    else:
        keep = [item for item in items if item[0][1] != item[0][0] + 1]
    keep.sort(key=lowest_first)
    return keep[:HOLISTIC_PAIR_LIMIT] if HOLISTIC_PAIR_LIMIT is not None else keep


def analyze_manuscript(sections: List[dict]) -> dict:
    """Holistic analysis: rates EVERY pair of sections (itertools.combinations), then keeps every pair worth judging.

    Every pair is rated on the starts of both sections, which carry each section's topic. The pairs worth judging (the cross-section
    pairs) go on to the AI review (see _select_pairs), in batches. sections: [{"name", "text"}]; kept pairs come back in manuscript order.
    """
    model = get_model()
    usable = [index for index, section in enumerate(sections) if len((section["text"] or "").split()) >= MIN_WORDS]
    combos = list(itertools.combinations(usable, 2))
    if not combos:
        return {"manuscript_score": None, "pairs": [], "pairs_considered": 0}
    heads = {index: head_window(sections[index]["text"]) for index in usable}
    order = {index: row for row, index in enumerate(usable)}
    head_vectors = _embed(model, [heads[index] for index in usable])
    embed_a = torch.stack([head_vectors[order[i]] for i, _ in combos])
    embed_b = torch.stack([head_vectors[order[j]] for _, j in combos])
    rated = _score_embeddings(model, embed_a, embed_b)

    ranked = _select_pairs(list(zip(combos, rated)), sections)
    pairs: List[dict] = []
    for (i, j), scores in sorted(ranked, key=lambda item: item[0]):
        entry = {"index_a": i, "index_b": j, "adjacent": False,
                 "section_a": sections[i]["name"], "section_b": sections[j]["name"],
                 "scores": scores, "culprits_a": [], "culprits_b": []}
        pairs.append(entry)
    return {"manuscript_score": calculate_manuscript_score([pair["scores"] for pair in pairs]),
            "pairs": pairs, "pairs_considered": len(combos)}
