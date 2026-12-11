"""Offline pairing coverage against a labelled set: no model rating, no AI request, no database.

    python scripts/pairing_coverage.py <dataset folder>

The folder holds ground_truth/ground_truth.csv (rows of type "planted": file, category, section_a, passage_a, section_b, passage_b).
For each planted problem it says how far pairing gets: pair generated, on the right category list, allowed to count, and chosen for
pair review. This measures PAIRING only, not detection. The answer key must be expert-validated before the numbers are called anything
but provisional. SCORING_PROFILES picks the profiles (default: the strict set).
"""
import asyncio
import collections
import csv
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SCORING_PROFILES", "applicability_v1,evidence_v1,numbers_v2,skim_v1,coverage_v1,understanding_v1,proof_v1")

from services import applicability, evidence, objectives, pairing, proof_gate, scoring_profiles, v7_scan  # noqa: E402
from services.ingestion import DocumentIngestionService  # noqa: E402
from services.parser import ManuscriptParserService  # noqa: E402

PARTS = {"Context Alignment": "objectives_alignment", "Operational Alignment": "methodology_fit",
         "Logical Support": "claim_support", "Evidence Consistency": "numeric_consistency"}
STAGES = ("generated", "right list", "can count", "chosen")


def norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


async def pairs_for(path):
    """(sections, roles, flow, chosen pair orders) the way a scan builds them, without the model or the AI."""
    raw, records = await DocumentIngestionService.extract_plaintext_from_upload(path.read_bytes(), path.name, include_metadata=True)
    parsed = ManuscriptParserService.parse_for_scan(raw, None, records)
    text = parsed["parsed_sections"]
    roles = parsed.get("section_roles", {})
    sections, _ = v7_scan.comparable_sections_report(text, parsed.get("section_order", list(text)), roles)
    if scoring_profiles.enabled("evidence_v1"):
        sections, roles = evidence.review_sections(sections, roles)
    roles = objectives.with_objective_role(sections, roles)["roles"]
    if scoring_profiles.enabled("proof_v1"):
        roles = proof_gate.plan_roles(sections, roles)
    rating = {key: 1.0 for key in v7_scan.DIMENSIONS}   # a placeholder: choosing pairs does not read it
    flow = v7_scan.assemble_flow(sections, [{"index_a": i, "index_b": j, "culprits_a": [], "culprits_b": [],
                                             "scores": {**rating, "overall_coherence": 1.0, "pair_weight": 1.0}}
                                            for i, j in pairing.rule_pairs(sections, roles)])
    chosen = {p["order"] for p in v7_scan.rule_selection(flow, sections, roles)}
    return sections, roles, flow, chosen


def stages(row, sections, roles, flow, chosen):
    """How far the planted relationship gets, or None when a passage is not in the parsed text."""
    def where(passage):
        key = norm(passage)[:80]
        return [i for i, s in enumerate(sections) if key and key in norm(s["text"])]
    first, second = where(row["passage_a"]), where(row["passage_b"])
    if not first or not second:
        return None
    reached = dict.fromkeys(STAGES, False)
    by_index = {(p["index_a"], p["index_b"]): p for p in flow}
    for i in first:
        for j in second:
            pair = by_index.get((min(i, j), max(i, j)))
            if i == j or pair is None:
                continue
            ra, rb = roles.get(sections[i]["name"]), roles.get(sections[j]["name"])
            listed = PARTS[row["category"]] in applicability.parts_for(ra, rb)
            counts = listed and not evidence.is_provisional(ra, rb)
            for stage, ok in zip(STAGES, (True, listed, counts, counts and pair["order"] in chosen)):
                reached[stage] = reached[stage] or ok
    return reached


async def main(folder):
    base = Path(folder)
    rows = [r for r in csv.DictReader(open(base / "ground_truth" / "ground_truth.csv", encoding="utf-8-sig")) if r["type"] == "planted"]
    table, missed, cache = collections.defaultdict(collections.Counter), [], {}
    for row in rows:
        if row["file"] not in cache:
            cache[row["file"]] = await pairs_for(base / row["file"])
        counter = table[row["category"]]
        counter["planted"] += 1
        got = stages(row, *cache[row["file"]])
        if got is None:
            counter["not located"] += 1
            continue
        counter.update({stage: int(ok) for stage, ok in got.items()})
        if not got["chosen"]:
            missed.append(f'{row["item_id"]}: stops after {([s for s in STAGES if got[s]] or ["nothing"])[-1]}')
    columns = ("planted",) + STAGES + ("not located",)
    print("category | " + " | ".join(columns))
    total = collections.Counter()
    for name, counter in table.items():
        total.update(counter)
        print(name, "|", " | ".join(str(counter[c]) for c in columns))
    print("TOTAL |", " | ".join(str(total[c]) for c in columns))
    for line in missed:
        print("  ", line)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
