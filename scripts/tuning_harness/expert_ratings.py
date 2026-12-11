"""Hook: compare the system's scores with expert ratings from a CSV (columns: paper_id, sub_part, rating) and report Spearman and QWK.

    python -m scripts.tuning_harness.expert_ratings --csv path/to/ratings.csv --system path/to/system_scores.json

system_scores.json is {paper_id: {sub_part: score_0_to_100}}, where the sub_part names are Context, Operational, Logical, Evidence.
Ratings are whole numbers. The system's score is turned into a rating on the same scale by min-max over the rated range (an
untuned mapping; Spearman does not depend on it). If the CSV does not exist the hook skips and says so.
"""
import argparse
import csv
import json
import os
import sys

from scripts.tuning_harness.stats import qwk, spearman


def run(csv_path: str, system_path: str) -> dict:
    if not csv_path or not os.path.exists(csv_path):
        message = f"Expert ratings: skipped, no CSV found at {csv_path!r} (columns: paper_id, sub_part, rating)."
        print(message)
        return {"skipped": True, "message": message}
    if not os.path.exists(system_path or ""):
        message = f"Expert ratings: skipped, no system scores file at {system_path!r}."
        print(message)
        return {"skipped": True, "message": message}
    system = json.load(open(system_path, encoding="utf-8"))
    rows = list(csv.DictReader(open(csv_path, encoding="utf-8")))
    pairs = [(float(r["rating"]), float(system[r["paper_id"]][r["sub_part"]])) for r in rows
             if r["paper_id"] in system and r["sub_part"] in system[r["paper_id"]]]
    if len(pairs) < 3:
        message = "Expert ratings: skipped, fewer than 3 rated items match the system scores."
        print(message)
        return {"skipped": True, "message": message}
    expert, scored = zip(*pairs)
    low, high = int(min(expert)), int(max(expert))
    lo, hi = min(scored), max(scored)
    mapped = [round(low + (s - lo) / (hi - lo) * (high - low)) if hi > lo else low for s in scored]
    out = {"skipped": False, "items": len(pairs), "spearman": spearman(expert, scored), "qwk": qwk([int(e) for e in expert], mapped, low, high)}
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default=os.path.join(os.path.dirname(__file__), "expert_ratings.csv"))
    parser.add_argument("--system", default=os.path.join(os.path.dirname(__file__), "output", "system_scores.json"))
    args = parser.parse_args()
    sys.exit(0 if run(args.csv, args.system) is not None else 1)
