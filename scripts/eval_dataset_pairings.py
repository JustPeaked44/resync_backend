"""Pairing accuracy on a labelled dataset (no AI is used): for every planted problem, is the pair that must be compared actually made?

    python scripts/eval_dataset_pairings.py <ground_truth.csv> <flow.json>

<flow.json> comes from the dry run of the real scan pipeline over the dataset's manuscripts (it stops before the AI review). A planted item has
two passages. We find the sections that contain them, then check whether the pipeline (1) read both, (2) made a pair joining those sections,
(3) put that pair on a category list (so a finding counts), and (4) chose it for the AI review.
"""
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import applicability  # noqa: E402


def norm(text):
    return re.sub(r"[^a-z0-9 ]+", "", re.sub(r"\s+", " ", (text or "").lower())).strip()


def locate(passage, sections):
    """Names of the sections whose text contains the passage (compared on a normalised 70-character core)."""
    core = norm(passage)[:70]
    return [name for name, text in sections.items() if core and core in norm(text)] if core else []


def evaluate(truth_path, flow_path):
    flows = json.load(open(flow_path, encoding="utf-8"))
    rows = list(csv.DictReader(open(truth_path, encoding="utf-8-sig")))
    out, by_cat = [], defaultdict(Counter)
    for row in rows:
        if row["type"] not in ("planted", "issue"):
            continue
        run = flows.get(row["file"]) or {}
        flow, sections = run.get("flow") or [], run.get("sections_text") or {}
        role_of = {item["name"]: item["role"] for item in run.get("sections") or []}
        for pair in flow:   # the dry run captures pairs before roles are attached: take them from the sections
            pair["listed"] = applicability.listed(role_of.get(pair["section_a"]), role_of.get(pair["section_b"]))
        a, b = locate(row["passage_a"], sections), locate(row["passage_b"], sections)
        result = {"item": row["item_id"], "file": row["file"], "category": row["category"], "read_a": bool(a), "read_b": bool(b),
                  "pair": False, "listed": False, "reviewed": False, "failed": run.get("failed")}
        for pair in flow:
            ends = {pair["section_a"], pair["section_b"]}
            if (set(a) & ends and set(b) & ends and (len(ends) == 2 or set(a) & set(b))) or (len(ends) == 1 and set(a) & set(b) & ends):
                result["pair"] = True
                result["listed"] |= bool(pair.get("listed"))
                result["reviewed"] |= bool(pair.get("reviewed"))
        out.append(result)
        c = by_cat[row["category"]]
        c["items"] += 1
        for key in ("read_a", "read_b", "pair", "listed", "reviewed"):
            c[key] += bool(result[key])
        c["all_four"] += bool(result["read_a"] and result["read_b"] and result["pair"] and result["listed"] and result["reviewed"])
    return out, by_cat


if __name__ == "__main__":
    out, by_cat = evaluate(sys.argv[1], sys.argv[2])
    total = Counter()
    print(f"{'category':26}{'items':>6}{'both read':>10}{'pair made':>10}{'on a list':>10}{'reviewed':>9}{'all':>5}")
    for cat, c in sorted(by_cat.items()):
        both = sum(1 for r in out if r["category"] == cat and r["read_a"] and r["read_b"])
        print(f"{cat:26}{c['items']:>6}{both:>10}{c['pair']:>10}{c['listed']:>10}{c['reviewed']:>9}{c['all_four']:>5}")
        total.update(c); total["both"] += both
    print(f"{'TOTAL':26}{total['items']:>6}{total['both']:>10}{total['pair']:>10}{total['listed']:>10}{total['reviewed']:>9}{total['all_four']:>5}")
    print("\nMissed (pair not made, not listed or not reviewed):")
    for r in out:
        if not (r["read_a"] and r["read_b"] and r["pair"] and r["listed"] and r["reviewed"]):
            why = [n for n, k in (("passage A not found in any section", "read_a"), ("passage B not found", "read_b"), ("no pair joins them", "pair"), ("pair on no list", "listed"), ("not chosen for AI review", "reviewed")) if not r[k]]
            print(f"  {r['item']:10} {r['category'][:20]:20} {'; '.join(why)}{' | scan failed: ' + r['failed'] if r['failed'] else ''}")
