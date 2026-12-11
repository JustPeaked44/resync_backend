"""v7 coherence scoring: occlusion masking for culprit sentences and a pair_weight-weighted manuscript score.

Imports torch, so it runs in the ML worker (local or Modal), never in the API process.
"""

import collections
import hashlib
import itertools
import math
import os
from functools import lru_cache
from typing import Dict, List, Optional

import spacy
import torch

from services.v7_model import MultiHeadMiniLM_v7
from services.v7_scan import SCORING_VERSION, manuscript_score, numeric_applicable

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


# ---- Profile skim_v1 (OFF by default): windows of every section instead of the start of each section only.
# This block is IDENTICAL in services/pairing.py and services/v7_logic.py (tests/test_skim.py checks the two copies match).
# Every number is an UNTUNED placeholder - needs labelled data. None was set from a fixture.
SKIM_WINDOW_WORDS = int(os.getenv("SKIM_WINDOW_WORDS", "170"))    # UNTUNED. Capped by skim_window_words() so a window fits the model's 256 tokens
SKIM_STEP_WORDS = int(os.getenv("SKIM_STEP_WORDS", "85"))         # UNTUNED
SKIM_M = int(os.getenv("SKIM_M", "3"))                            # UNTUNED: lowest-matching window pairs scored per pair of sections
SKIM_PERCENTILE = float(os.getenv("SKIM_PERCENTILE", "10"))       # UNTUNED
# Weakest link: the pair score is a low percentile of its window scores. "original" keeps only the original 170-word pair's scores.
# Design choice, no source, pending expert validation.
SKIM_AGGREGATION = os.getenv("SKIM_AGGREGATION", "percentile")
SKIM_MAX_WINDOWS = int(os.getenv("SKIM_MAX_WINDOWS", "400"))      # UNTUNED: hard cap on windows per scan; over it the step is widened and coverage reported
SKIM_TOKENS_PER_WORD = 1.5   # design choice, untuned: a safe words-to-tokens estimate, so a window never needs more than the model's 256 tokens


def skim_enabled() -> bool:
    return "skim_v1" in [name.strip() for name in os.getenv("SCORING_PROFILES", "").split(",")]


def skim_window_words(max_tokens: int = 256) -> int:
    return max(1, min(SKIM_WINDOW_WORDS, int(max_tokens / SKIM_TOKENS_PER_WORD)))


def window_count(length: int, window: int, step: int) -> int:
    """N = ceil((L - w) / s) + 1 windows for a section of L words; a section of w words or fewer is one window (none when empty)."""
    if length <= 0:
        return 0
    if length <= window:
        return 1
    return math.ceil((length - window) / step) + 1


def window_ranges(length: int, window: int, step: int) -> list:
    """[(start, end)] word ranges of the windows. The last one is moved back so it ends at the section's end and is full size."""
    count = window_count(length, window, step)
    if count == 0:
        return []
    if length <= window:
        return [(0, length)]
    starts = []
    for k in range(count):
        start = min(k * step, length - window)
        if not starts or start != starts[-1]:
            starts.append(start)
    return [(start, start + window) for start in starts]


def plan_step(lengths: list, window: int, step: int, cap: Optional[int]) -> tuple:
    """(step used, widened, over_cap): the smallest step at or above `step` for which all sections together need at most `cap`
    windows. Widening the step (past the window size it leaves gaps) lowers coverage, which the caller reports. over_cap is True
    when even the widest step cannot fit the cap (every long section keeps a start and an end window)."""
    def total(s: int) -> int:
        return sum(window_count(n, window, s) for n in lengths)
    if cap is None or total(step) <= cap:
        return step, False, False
    widest = max(max(lengths, default=0), step)
    if total(widest) > cap:
        return widest, True, True
    low, high = step, widest
    while low < high:
        middle = (low + high) // 2
        if total(middle) <= cap:
            high = middle
        else:
            low = middle + 1
    return low, True, False


def coverage(lengths: list, scored_ranges: list) -> float:
    """Words covered by at least one scored window / total words. scored_ranges[i] is the list of (start, end) ranges scored in section i."""
    total = sum(lengths)
    if total <= 0:
        return 0.0
    covered = 0
    for ranges in scored_ranges:
        end_of_last = -1
        for start, end in sorted(ranges):
            start = max(start, end_of_last)
            if end > start:
                covered += end - start
                end_of_last = end
    return covered / total


def percentile(values: list, q: float) -> float:
    """The q-th percentile (0 to 100) by linear interpolation: the weakest-link score of a pair's window scores."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * min(max(q, 0.0), 100.0) / 100.0
    low = int(math.floor(position))
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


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


# ---- skim_v1: each window is embedded ONCE (the encoder reads each side on its own), cached by text hash + SCORING_VERSION, and
# reused in every pair; only the joint layer and the heads run per pair. Off unless SCORING_PROFILES lists skim_v1.
SKIM_CACHE_MAX = int(os.getenv("SKIM_CACHE_MAX", "4096"))   # UNTUNED: windows kept in memory
_EMBED_CACHE: "collections.OrderedDict[str, torch.Tensor]" = collections.OrderedDict()
CACHE_STATS = {"hits": 0, "misses": 0}


def _skim_key(text: str) -> str:
    return hashlib.sha256(f"{SCORING_VERSION}\0{text}".encode("utf-8")).hexdigest()


def _embed_cached(model: MultiHeadMiniLM_v7, texts: List[str]) -> "torch.Tensor":
    """One encoding per distinct text: a text seen before (unchanged, same SCORING_VERSION) is not encoded again."""
    keys = [_skim_key(text) for text in texts]
    missing = {}
    for key, text in zip(keys, texts):
        if key in _EMBED_CACHE:
            CACHE_STATS["hits"] += 1
            _EMBED_CACHE.move_to_end(key)
        elif key not in missing:
            missing[key] = text
    if missing:
        CACHE_STATS["misses"] += len(missing)
        for key, vector in zip(missing, _embed(model, list(missing.values()))):
            _EMBED_CACHE[key] = vector
    out = torch.stack([_EMBED_CACHE[key] for key in keys]) if keys else torch.empty(0)
    while len(_EMBED_CACHE) > SKIM_CACHE_MAX:
        _EMBED_CACHE.popitem(last=False)
    return out


def _skim_rate(model: MultiHeadMiniLM_v7, sections: List[dict], usable: List[int], combos: list) -> tuple:
    """(rated, per-pair skim info, summary): the pair scores under skim_v1. For each pair of sections the cheap screen is the cosine
    similarity between window embeddings; the heads run on the SKIM_M lowest-matching window pairs plus the original 170-word pair."""
    window = skim_window_words(MAX_TOKENS)
    words = {index: (sections[index]["text"] or "").split() for index in usable}
    lengths = [len(words[index]) for index in usable]
    step, widened, over_cap = plan_step(lengths, window, SKIM_STEP_WORDS, SKIM_MAX_WINDOWS)
    ranges = {index: window_ranges(len(words[index]), window, step) for index in usable}
    texts = {index: [" ".join(words[index][a:b]) for a, b in ranges[index]] for index in usable}
    counts = {index: len(texts[index]) for index in usable}
    embedded = _embed_cached(model, [text for index in usable for text in texts[index]])
    vectors, at = {}, 0
    for index in usable:
        vectors[index] = embedded[at:at + counts[index]]
        at += counts[index]
    heads = {index: head_window(sections[index]["text"]) for index in usable}
    head_vectors = _embed_cached(model, [heads[index] for index in usable])
    head_at = {index: row for row, index in enumerate(usable)}
    scored_ranges = {index: [] for index in usable}
    rated, info, scored_total = [], {}, 0
    for i, j in combos:
        a, b = torch.nn.functional.normalize(vectors[i], dim=1), torch.nn.functional.normalize(vectors[j], dim=1)
        similarity = (a @ b.T).flatten()
        lowest = torch.argsort(similarity)[:SKIM_M].tolist()
        picks = [(divmod(k, counts[j])) for k in lowest]
        rows_a = [vectors[i][x] for x, _ in picks] + [head_vectors[head_at[i]]]
        rows_b = [vectors[j][y] for _, y in picks] + [head_vectors[head_at[j]]]
        scored = _score_embeddings(model, torch.stack(rows_a), torch.stack(rows_b))
        original = scored[-1]
        if SKIM_AGGREGATION == "percentile":
            scores = {key: percentile([row[key] for row in scored], SKIM_PERCENTILE) for key in SCORE_KEYS if key != "pair_weight"}
            scores["pair_weight"] = original["pair_weight"]
        else:
            scores = dict(original)
        windows = scored[:-1]
        weakest = min(range(len(windows)), key=lambda n: windows[n]["overall_coherence"]) if windows else None
        for x, y in picks:
            scored_ranges[i].append(ranges[i][x])
            scored_ranges[j].append(ranges[j][y])
        scored_ranges[i].append((0, len(heads[i].split())))
        scored_ranges[j].append((0, len(heads[j].split())))
        scored_total += len(scored)
        rated.append(scores)
        info[(i, j)] = {"windows_scored": len(scored), "original": {key: round(original[key], 4) for key in SCORE_KEYS},
                        "scored_ranges": {"section_a": [list(ranges[i][x]) for x, _ in picks] + [[0, len(heads[i].split())]],
                                          "section_b": [list(ranges[j][y]) for _, y in picks] + [[0, len(heads[j].split())]]},
                        "weakest_window": None if weakest is None else {
                            "text_a": texts[i][picks[weakest][0]], "text_b": texts[j][picks[weakest][1]],
                            "similarity": round(float(similarity[lowest[weakest]]), 4),
                            "scores": {key: round(windows[weakest][key], 4) for key in SCORE_KEYS}}}
    summary = {"profile": "skim_v1", "window_words": window, "step_words": step, "step_requested": SKIM_STEP_WORDS,
               "windows_total": sum(counts.values()), "windows_scored": scored_total, "window_cap": SKIM_MAX_WINDOWS,
               "step_widened": widened, "cap_cannot_be_met": over_cap,
               "coverage": round(coverage(lengths, [scored_ranges[index] for index in usable]), 4),
               "m": SKIM_M, "aggregation": SKIM_AGGREGATION, "percentile": SKIM_PERCENTILE,
               "cache": dict(CACHE_STATS)}
    return rated, info, summary


def _select_pairs(items: List[tuple], sections: List[dict]) -> List[tuple]:
    """The (pair, scores) items to review: every pair of sections, lowest-rated first (owner decision 2026-12-09: every section is paired
    with every other section as a cross-section pair; there are no neighbour pairs). Cut to HOLISTIC_PAIR_LIMIT only when that limit is set."""
    keep = sorted(items, key=lambda item: (item[1]["overall_coherence"], item[0]))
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
    skim_info, skim_summary = {}, None
    if skim_enabled():   # candidate profile: OFF by default
        rated, skim_info, skim_summary = _skim_rate(model, sections, usable, combos)
    else:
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
        if skim_summary is not None:
            entry["skim"] = skim_info[(i, j)]
        pairs.append(entry)
    result = {"manuscript_score": calculate_manuscript_score([pair["scores"] for pair in pairs]),
              "pairs": pairs, "pairs_considered": len(combos)}
    if skim_summary is not None:
        result["skim"] = skim_summary
    return result
