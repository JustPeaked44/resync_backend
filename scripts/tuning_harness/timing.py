"""Cold (empty embedding cache) and warm timings of the model, default against skim_v1, on the same cases. Model time only; the model is
loaded before anything is timed. The default path has no embedding cache, so its "warm" run is simply the same input scored again.

    python -m scripts.tuning_harness.timing
"""
import os
import statistics
import time

from scripts.tuning_harness import data
from scripts.tuning_harness.harness import OUT, peak_mb   # sets the model path and the working directory
from services import v7_logic


def run(sections, skim_on: bool) -> float:
    os.environ["SCORING_PROFILES"] = "skim_v1" if skim_on else ""
    start = time.perf_counter()
    v7_logic.analyze_manuscript([{"name": s["name"], "text": s["text"]} for s in sections])
    return time.perf_counter() - start


def cold_and_warm(sections, skim_on: bool):
    v7_logic._EMBED_CACHE.clear()
    cold = run(sections, skim_on)
    return cold, run(sections, skim_on)


def main() -> None:
    v7_logic.get_model()
    pairs = [c["sections"] for c in data.build_cases()]
    paper = [data.section(role, sentences) for role, sentences in data.base_paper().items()]
    run(pairs[0], False)   # first-call overhead of the libraries, not timed
    lines = [f"{'input':30}{'profile':9}{'cold mean s':>12}{'cold median':>12}{'warm mean s':>12}{'warm median':>12}"]
    for label, inputs in ((f"one pair ({len(pairs)} cases)", pairs), (f"whole paper, {len(paper)} sections x5", [paper] * 5)):
        for name, skim_on in (("default", False), ("skim_v1", True)):
            times = [cold_and_warm(s, skim_on) for s in inputs]
            cold, warm = [t[0] for t in times], [t[1] for t in times]
            lines.append(f"{label:30}{name:9}{statistics.mean(cold):12.3f}{statistics.median(cold):12.3f}"
                         f"{statistics.mean(warm):12.3f}{statistics.median(warm):12.3f}")
    lines.append(f"peak memory of this process: {peak_mb()} MB")
    text = "\n".join(lines)
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "timing.txt"), "w", encoding="utf-8").write(text)
    print(text)


if __name__ == "__main__":
    main()
