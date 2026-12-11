"""Stage 2: the existing whole-paper check (services/full_check.py, unchanged) on five invented papers holding one contradiction each and two
invented clean papers. Counts only: it makes NO accuracy claim.

A contradiction paper is the whole invented base paper with one section replaced by its defective version, so the check sees every section,
as in a scan (the earlier experiments saw only two sections). Clean papers: the base paper itself and the first of tests/fixtures/clean_papers.json.
full_check.apply_full_check runs as in a scan (its own retries and extra passes), with the answer cache off; the report's severity rules
(v7_scan.enforce_severity) are then applied to each pair it adds. The rest of the report pipeline is not run.

Requests per paper: one per reading group (--plan prints them), one to compare, and one to confirm when the comparison suggests anything.
Never more than HARD_CAP in a run, retries included, counted by wrapping the client's send function here.

    python -m scripts.tuning_harness.gemini_stage2 --plan
    python -m scripts.tuning_harness.gemini_stage2 --env-file path/to/.env
"""
import argparse
import asyncio
import json
import os

from scripts.tuning_harness.gemini_control import CASES
from scripts.tuning_harness.gemini_sample import CapReached, load_key, model_text

HARD_CAP = 40


def papers():
    from scripts.tuning_harness import data
    base = [data.section(role, sentences) for role, sentences in data.base_paper().items()]
    by_id = {c["id"]: c for c in data.build_cases()}
    out = []
    for first, second in CASES:
        case = by_id[f"contradiction-middle-{first}-{second}"]
        changed = {s["name"]: s for s in case["sections"]}
        out.append({"label": f"{first} / {second}", "inserted": case["inserted"], "sections": [dict(changed.get(s["name"], s)) for s in base]})
    out.append({"label": "clean: base paper", "inserted": None, "sections": [dict(s) for s in base]})
    fixture = json.load(open(os.path.join("tests", "fixtures", "clean_papers.json"), encoding="utf-8"))["papers"][0]
    out.append({"label": f"clean: {fixture['title']}", "inserted": None, "sections": [dict(s) for s in fixture["sections"]]})
    return out


def reading_requests(sections) -> int:
    from services import full_check as f
    jobs = [(i, chunk) for i, s in enumerate(sections) if len(s["text"].split()) >= f.MIN_SECTION_WORDS for chunk in f.chunk_text(s["text"])]
    return min(len(f.pack_jobs(jobs, f.MAX_CHUNK_CALLS)), f.MAX_CHUNK_CALLS)


async def main(env_file: str, plan: bool) -> None:
    os.environ["VERDICT_CACHE"] = "off"
    os.environ.setdefault("GEMINI_RPM", "8")   # below the limiter's default of 14
    load_key(env_file)
    from scripts.tuning_harness import data   # noqa: F401
    from scripts.tuning_harness.harness import OUT
    all_papers = papers()
    reads = [reading_requests(p["sections"]) for p in all_papers]
    low, high = sum(r + 1 for r in reads), sum(r + 2 for r in reads)
    print(f"papers {len(all_papers)} | reading requests per paper {reads} | requests expected {low} to {high} (confirm only when something is suggested) | hard cap {HARD_CAP}")
    if plan:
        return
    if not os.environ.get("GEMINI_API_KEY"):
        print("Stage 2: skipped, no GEMINI_API_KEY.")
        return
    from services import gemini, full_check, v7_scan

    sent, log, send, current = [], [], gemini._send, {}

    async def capped_send(payload, key):
        if len(sent) >= HARD_CAP:
            raise CapReached(f"cap of {HARD_CAP} requests reached")
        sent.append(1)
        prompt = payload["contents"][0]["parts"][0]["text"]
        step = "compare" if prompt.startswith("Below are statements") else "confirm" if prompt.startswith("A tool suspects") else "read"
        entry = {"request": len(sent), "paper": current["label"], "step": step, "prompt": prompt}
        log.append(entry)
        try:
            response = await send(payload, key)
        except Exception as exc:
            entry["status"] = type(exc).__name__
            raise
        entry.update(status=response.status_code, raw_response=response.text)
        return response

    suggested, confirm = [], full_check._confirm

    async def watched_confirm(candidates):
        verdicts = await confirm(candidates)
        suggested.append((candidates, verdicts))
        return verdicts

    gemini._send, full_check._confirm = capped_send, watched_confirm
    os.makedirs(OUT, exist_ok=True)
    results = []
    for number, paper in enumerate(all_papers, 1):
        current["label"] = paper["label"]
        gemini.scan_context.set(f"harness-stage2-{number}")
        sections, inserted = paper["sections"], paper["inserted"]
        flow, status, before = [], {}, len(sent)
        suggested.clear()
        await full_check.apply_full_check(flow, sections, {s["name"]: s.get("role") for s in sections}, status=status)
        candidates, verdicts = suggested[-1] if suggested else ([], {})
        text_of = {s["name"]: s["text"] for s in sections}
        about = lambda quote: bool(inserted) and (quote.rstrip(".") in inserted or inserted.rstrip(".") in quote)
        findings = []
        for n, c in enumerate(candidates, 1):
            findings.append({"sections": [c["a"]["section"], c["b"]["section"]], "quotes": [c["a"]["quote"], c["b"]["quote"]],
                             "quotes_verbatim": [c[side]["quote"] in text_of[c[side]["section"]] for side in ("a", "b")],
                             "severity_suggested": c["severity"], "confirmed": n in verdicts,
                             "severity_confirmed": verdicts.get(n, {}).get("severity"),
                             "involves_inserted_sentence": about(c["a"]["quote"]) or about(c["b"]["quote"])})
        report_severity = {}
        for pair in flow:
            explanation = pair["explanation"]
            v7_scan.enforce_severity(explanation, (pair["section_a"], pair["section_b"]))
            report_severity[f"{pair['section_a']} / {pair['section_b']}"] = explanation["severity"]
        reads_text = "".join(model_text(e.get("raw_response", "")) for e in log[before:] if e["step"] == "read")
        hits = [f for f in findings if f["confirmed"] and f["involves_inserted_sentence"]]
        row = {"paper": paper["label"], "inserted_sentence": inserted, "state": status.get("state"), "requests": len(sent) - before,
               "inserted_sentence_listed_by_the_reading_step": bool(inserted) and inserted.rstrip(".") in reads_text,
               "suggested_by_compare_with_inserted_sentence": any(f["involves_inserted_sentence"] for f in findings),
               "flagged": bool(hits), "findings": findings, "report_severity": report_severity,
               "confirmed_findings": sum(f["confirmed"] for f in findings)}
        results.append(row)
        print(json.dumps(row, ensure_ascii=False))
    defects = [r for r in results if r["inserted_sentence"]]
    clean = [r for r in results if not r["inserted_sentence"]]
    summary = {"flagged_inserted_sentence": sum(r["flagged"] for r in defects), "of": len(defects),
               "clean_papers_with_a_confirmed_finding": sum(r["confirmed_findings"] > 0 for r in clean), "clean_papers": len(clean),
               "confirmed_findings_on_clean_papers": sum(r["confirmed_findings"] for r in clean),
               "states": [r["state"] for r in results], "requests_sent": len(sent),
               "failed_or_rate_limited": [str(e.get("status")) for e in log if e.get("status") != 200]}
    json.dump({"summary": summary, "cases": results, "requests": log}, open(os.path.join(OUT, "gemini_stage2.json"), "w", encoding="utf-8"), indent=1)
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default="")
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.env_file, args.plan))
