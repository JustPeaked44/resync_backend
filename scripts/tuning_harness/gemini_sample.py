"""Small Gemini sample (not run by the harness): reviews a few logical-contradiction cases with the PRODUCTION BATCH prompt and reports what
Gemini answered and what the app's parsing kept. All text is invented. It makes NO accuracy claim: six cases are a demonstration.

Each case is its own invented manuscript, so each is one batch holding one pair (a real scan puts several pairs of one paper in a batch).
As in a real scan: both sections whole, the paper-objective note (objectives.with_objective_role over the whole invented paper), the pair
as v7_scan.assemble_flow builds it from the real model's ratings, and the app's own parsing (v7_explain.explain_batch).

Requests: planned 6 (one per case), no retry of explain_batch. This run stops at RUN_CAP requests and the file never allows more than
HARD_CAP, counted by wrapping the client's send function here (services/gemini.py is not modified).

    python -m scripts.tuning_harness.gemini_sample --env-file path/to/.env
The key is read from the file's GEMINI_API_KEY line (or the environment) and is never printed or saved.
"""
import argparse
import asyncio
import json
import os

CASES = [("results", "conclusion"), ("objectives", "methodology"), ("methodology", "results"), ("abstract", "results"),
         ("objectives", "conclusion"), ("discussion", "conclusion")]   # logical contradictions, inserted in the MIDDLE of the second section
HARD_CAP = 18
RUN_CAP = min(len(CASES), HARD_CAP)
SCAN = "harness-gemini-sample"


class CapReached(RuntimeError):
    pass


def load_key(env_file: str) -> None:
    if env_file and os.path.exists(env_file):
        for line in open(env_file, encoding="utf-8"):
            if line.startswith("GEMINI_API_KEY="):
                os.environ["GEMINI_API_KEY"] = line.split("=", 1)[1].strip().strip('"').strip("'")


def model_text(body: str) -> str:
    try:
        return "".join(part.get("text", "") for part in json.loads(body)["candidates"][0]["content"]["parts"])
    except Exception:
        return ""


async def main(env_file: str) -> None:
    load_key(env_file)
    if not os.environ.get("GEMINI_API_KEY"):
        print("Gemini sample: skipped, no GEMINI_API_KEY.")
        return
    from scripts.tuning_harness import data
    from scripts.tuning_harness.harness import OUT   # sets the model path and the working directory
    from services import gemini, objectives, v7_explain, v7_logic, v7_scan

    sent, log, send = [], [], gemini._send

    async def capped_send(payload, key):
        if len(sent) >= RUN_CAP:
            raise CapReached(f"cap of {RUN_CAP} requests reached")
        sent.append(1)
        entry = {"request": len(sent), "prompt": payload["contents"][0]["parts"][0]["text"]}
        log.append(entry)
        try:
            response = await send(payload, key)
        except Exception as exc:
            entry["status"] = type(exc).__name__
            raise
        entry.update(status=response.status_code, raw_response=response.text)
        return response

    gemini._send = capped_send
    gemini.scan_context.set(SCAN)
    v7_explain.EXPLAIN_ATTEMPTS = 1   # in this process only: one attempt per case, so the run is 6 requests
    os.makedirs(OUT, exist_ok=True)
    v7_logic.get_model()
    os.environ["SCORING_PROFILES"] = ""
    by_id = {c["id"]: c for c in data.build_cases()}
    paper = data.base_paper()
    results = []
    for first, second in CASES:
        case = by_id[f"contradiction-middle-{first}-{second}"]
        sections = [dict(s) for s in case["sections"]]
        changed = {s["name"]: s for s in sections}
        whole = [changed.get(data.section(role, text)["name"], data.section(role, text)) for role, text in paper.items()]
        objective = objectives.with_objective_role(whole, {s["name"]: s["role"] for s in whole})["objective"]
        v7_explain.PAPER_OBJECTIVE.set(objective)
        rated = v7_logic.analyze_manuscript([{"name": s["name"], "text": s["text"]} for s in sections])
        pair = v7_scan.assemble_flow(sections, rated["pairs"])[0]
        item = {"id": 1, "role_a": pair["section_a"], "text_a": sections[0]["text"], "role_b": pair["section_b"], "text_b": sections[1]["text"],
                "scores": dict(pair["scores"], pair_weight=pair["pair_weight"], pair_score=pair["pair_score"],
                               numeric_applicable=pair["numeric_applicable"]),
                "culprits_a": pair["culprit_sentences"]["section_a"], "culprits_b": pair["culprit_sentences"]["section_b"],
                "adjacent": pair["adjacent"]}
        before = len(sent)
        with gemini.purpose("pair batches"):
            answers = await v7_explain.explain_batch([item])
        kept = answers.get(1)
        entry = log[-1] if len(sent) > before else {}
        raw = model_text(entry.get("raw_response", ""))
        try:
            answered = json.loads(raw)["pairs"][0]
        except Exception:
            answered = {}
        texts = item["text_a"] + "\n" + item["text_b"]

        def count(quotes):
            verbatim = [q for q in quotes if q and q in texts]
            return len(verbatim), len([q for q in verbatim if q in case["inserted"] or case["inserted"] in q])

        raw_quotes = [i.get("quote") or "" for i in answered.get("highlighted_inconsistencies") or [] if isinstance(i, dict)]
        kept_quotes = [i.get("quote") or "" for i in (kept or {}).get("highlighted_inconsistencies", [])]
        row = {"pair": [first, second], "requests": len(sent) - before, "status": entry.get("status"),
               "objective_note_in_prompt": "general objective" in entry.get("prompt", ""),
               "inserted_text_in_prompt": case["inserted"] in entry.get("prompt", ""), "inserted_sentence": case["inserted"],
               "raw": {"severity": answered.get("severity"), "quotes": raw_quotes, "verbatim_and_overlap": count(raw_quotes)},
               "kept": None if kept is None else {"severity": kept.get("severity"), "quotes": kept_quotes, "verbatim_and_overlap": count(kept_quotes)},
               "dropped_quotes": [q for q in raw_quotes if q not in kept_quotes], "raw_text": raw}
        row["caught"] = bool(kept) and kept.get("severity") not in (None, "None") and count(kept_quotes)[0] > 0
        results.append(row)
        print(json.dumps(row, ensure_ascii=False))
    summary = {"caught": sum(r["caught"] for r in results), "of": len(results), "requests_sent": len(sent),
               "statuses": [str(e.get("status")) for e in log],
               "answers_with_a_verbatim_quote_overlapping_the_inserted_sentence": {
                   "raw": sum(r["raw"]["verbatim_and_overlap"][1] > 0 for r in results),
                   "kept": sum(bool(r["kept"]) and r["kept"]["verbatim_and_overlap"][1] > 0 for r in results)}}
    json.dump({"summary": summary, "cases": results, "requests": log}, open(os.path.join(OUT, "gemini_sample_batch.json"), "w", encoding="utf-8"), indent=1)
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default="")
    asyncio.run(main(parser.parse_args().env_file))
