"""Stage 1 of the test of why the production prompt misses contradictions (not run by the harness). All text is invented. Counts only: it
makes NO accuracy claim.

  A  the production batch prompt with the model scores removed, on five contradiction cases
  B  the same scores-removed prompt on the same five pairs WITHOUT the inserted sentence
  C  one direct question on those five clean pairs

In A and B the only change to the production prompt is that the two lines carrying score values are deleted from the pair block ("Model
scores (0 to 1): ..." and "Pair score for the Strong/Fair/Weak assessment (0 to 1): ..."). The rules that mention model scores stay as they
are. The change is made in this process only; no file under services/ is edited. --dry-run sends nothing and checks that A's prompts equal
the saved production prompts of gemini_sample.py minus those two lines.

Requests: 15 expected. Never more than HARD_CAP, retries included, counted by wrapping the client's send function here.

    python -m scripts.tuning_harness.gemini_stage1 --env-file path/to/.env [--dry-run]
"""
import argparse
import asyncio
import json
import os
import re

from scripts.tuning_harness.gemini_control import CASES, QUESTION
from scripts.tuning_harness.gemini_sample import CapReached, load_key, model_text

HARD_CAP = 18
SCORE_LINES = ("Model scores (0 to 1):", "Pair score for the Strong/Fair/Weak assessment (0 to 1):")


def without_score_lines(text: str) -> str:
    return "".join(line for line in text.splitlines(keepends=True) if not line.startswith(SCORE_LINES))


async def main(env_file: str, dry_run: bool) -> None:
    load_key(env_file)
    if not os.environ.get("GEMINI_API_KEY"):
        print("Stage 1: skipped, no GEMINI_API_KEY.")
        return
    from scripts.tuning_harness import data
    from scripts.tuning_harness.harness import OUT
    import httpx
    from services import gemini, objectives, v7_explain, v7_logic, v7_scan

    sent, log, send = [], [], gemini._send

    async def capped_send(payload, key):
        if len(sent) >= HARD_CAP:
            raise CapReached(f"cap of {HARD_CAP} requests reached")
        sent.append(1)
        entry = {"request": len(sent), "prompt": payload["contents"][0]["parts"][0]["text"]}
        log.append(entry)
        if dry_run:   # nothing leaves the machine
            fake = json.dumps({"pairs": [{"pair_id": "1", "severity": "None"}]})
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": fake}]}}]},
                                  request=httpx.Request("POST", "http://dry.invalid"))
        try:
            response = await send(payload, key)
        except Exception as exc:
            entry["status"] = type(exc).__name__
            raise
        entry.update(status=response.status_code, raw_response=response.text)
        return response

    block = v7_explain._pair_block
    v7_explain._pair_block = lambda item: without_score_lines(block(item))   # the one variable, in this process only
    v7_explain.EXPLAIN_ATTEMPTS = 1
    gemini._send = capped_send
    gemini.scan_context.set("harness-gemini-stage1")
    os.makedirs(OUT, exist_ok=True)
    v7_logic.get_model()
    os.environ["SCORING_PROFILES"] = ""
    by_id = {c["id"]: c for c in data.build_cases()}
    paper = data.base_paper()

    def build_item(first, second, sections):
        changed = {s["name"]: s for s in sections}
        whole = [changed.get(data.section(role, text)["name"], data.section(role, text)) for role, text in paper.items()]
        v7_explain.PAPER_OBJECTIVE.set(objectives.with_objective_role(whole, {s["name"]: s["role"] for s in whole})["objective"])
        rated = v7_logic.analyze_manuscript([{"name": s["name"], "text": s["text"]} for s in sections])
        pair = v7_scan.assemble_flow(sections, rated["pairs"])[0]
        return {"id": 1, "role_a": pair["section_a"], "text_a": sections[0]["text"], "role_b": pair["section_b"], "text_b": sections[1]["text"],
                "scores": dict(pair["scores"], pair_weight=pair["pair_weight"], pair_score=pair["pair_score"],
                               numeric_applicable=pair["numeric_applicable"]),
                "culprits_a": pair["culprit_sentences"]["section_a"], "culprits_b": pair["culprit_sentences"]["section_b"],
                "adjacent": pair["adjacent"]}

    results = []
    for arm in ("A", "B", "C"):
        for first, second in CASES:
            case = by_id[f"contradiction-middle-{first}-{second}"]
            sections = [dict(s) for s in (case["sections"] if arm == "A" else case["clean_sections"])]
            text_a, text_b = sections[0]["text"], sections[1]["text"]
            inserted = case["inserted"] if arm == "A" else None
            before, row = len(sent), {"arm": arm, "pair": [first, second], "inserted_sentence": inserted, "error": None}
            if arm == "C":
                try:
                    response = await gemini.post_gemini_with_retry({"contents": [{"role": "user", "parts": [{"text":
                        f"{QUESTION}\n\nPassage 1:\n{text_a}\n\nPassage 2:\n{text_b}"}]}], "generationConfig": {"temperature": 0, "seed": 7}})
                    response.raise_for_status()
                    answer = model_text(response.text)
                except Exception as exc:
                    answer, row["error"] = "", type(exc).__name__
                quotes = [q.strip() for q in re.findall(r'["“]([^"“”\n]{12,})["”]', answer)]
                row.update(answer=answer, answered_yes=answer.lstrip(" *#\n").lower().startswith("yes"), quotes=quotes)
            else:
                item = build_item(first, second, sections)
                with gemini.purpose("pair batches"):
                    answers = await v7_explain.explain_batch([item])
                kept = answers.get(1)
                raw = model_text(log[-1].get("raw_response", "")) if len(sent) > before else ""
                try:
                    answered = json.loads(raw)["pairs"][0]
                except Exception:
                    answered, row["error"] = {}, None if dry_run else "no readable answer"
                quotes = [i.get("quote") or "" for i in (kept or {}).get("highlighted_inconsistencies", [])]
                row.update(raw_severity=answered.get("severity"), kept_severity=(kept or {}).get("severity"), quotes=quotes,
                           raw_quotes=[i.get("quote") or "" for i in answered.get("highlighted_inconsistencies") or [] if isinstance(i, dict)],
                           raw_text=raw, answered_yes=(kept or {}).get("severity") not in (None, "None"))
            verbatim = [q for q in row["quotes"] if q and (q.rstrip(".") in text_a or q.rstrip(".") in text_b)]
            row.update(requests=len(sent) - before, quotes_total=len(row["quotes"]), quotes_verbatim=len(verbatim),
                       quotes_the_inserted_sentence=bool(inserted) and any(inserted.rstrip(".") in q or q.rstrip(".") in inserted for q in verbatim))
            if arm == "C":
                row["quotes_the_inserted_sentence"] = bool(inserted) and inserted.rstrip(".") in row["answer"]
            results.append(row)

    if dry_run:
        old = json.load(open(os.path.join(OUT, "gemini_sample_batch.json"), encoding="utf-8"))["requests"]
        production = []
        for entry in old:   # a retried request repeats its prompt
            if entry["prompt"] not in production:
                production.append(entry["prompt"])
        same = [without_score_lines(p) == log[i]["prompt"] for i, p in enumerate(production[:5])]
        removed = [len(p.splitlines()) - len(log[i]["prompt"].splitlines()) for i, p in enumerate(production[:5])]
        print("dry run, nothing sent. prompts built:", len(sent), "| arm A equals production minus the score lines:", same, "| lines removed:", removed)
        print("score values left in any A or B prompt:", any(l.startswith(SCORE_LINES) for e in log[:10] for l in e["prompt"].splitlines()))
        return

    summary = {}
    for arm in ("A", "B", "C"):
        rows = [r for r in results if r["arm"] == arm]
        summary[arm] = {"cases": len(rows), "answered_yes": sum(r["answered_yes"] for r in rows),
                        "with_a_verbatim_quote": sum(r["answered_yes"] and r["quotes_verbatim"] > 0 for r in rows),
                        "quoted_the_inserted_sentence": sum(r["quotes_the_inserted_sentence"] for r in rows),
                        "quotes_verbatim": sum(r["quotes_verbatim"] for r in rows), "quotes_total": sum(r["quotes_total"] for r in rows),
                        "severities": [r.get("kept_severity") for r in rows] if arm != "C" else None,
                        "errors": [r["error"] for r in rows if r["error"]]}
    summary.update(requests_sent=len(sent), statuses=[str(e.get("status")) for e in log])
    json.dump({"summary": summary, "cases": results, "requests": log}, open(os.path.join(OUT, "gemini_stage1.json"), "w", encoding="utf-8"), indent=1)
    for r in results:
        print(json.dumps({k: v for k, v in r.items() if k not in ("raw_text",)}, ensure_ascii=False))
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.env_file, args.dry_run))
