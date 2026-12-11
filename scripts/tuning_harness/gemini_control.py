"""Control experiment for the Gemini sample (not run by the harness). The same invented contradiction cases, both sections whole, but
NO model scores, NO rules and NO app parsing: one direct question. It tells apart "Gemini cannot see the contradiction" from "the production
prompt leads it away". It makes NO accuracy claim: five cases are a demonstration.

Requests: 5 expected (one per case). The client's own retry loop may resend after a timeout or a 429; the file never allows more than
HARD_CAP requests, counted by wrapping the client's send function here (services/gemini.py is not modified).

    python -m scripts.tuning_harness.gemini_control --env-file path/to/.env
"""
import argparse
import asyncio
import json
import os
import re

from scripts.tuning_harness.gemini_sample import CASES as ALL_CASES, CapReached, load_key, model_text

CASES = ALL_CASES[:5]   # the five that got an answer from the production prompt
HARD_CAP = 18
QUESTION = "Do these two passages contradict each other? Quote the conflicting sentences verbatim from the text."


async def main(env_file: str) -> None:
    load_key(env_file)
    if not os.environ.get("GEMINI_API_KEY"):
        print("Gemini control: skipped, no GEMINI_API_KEY.")
        return
    from scripts.tuning_harness import data
    from scripts.tuning_harness.harness import OUT
    from services import gemini

    sent, log, send = [], [], gemini._send

    async def capped_send(payload, key):
        if len(sent) >= HARD_CAP:
            raise CapReached(f"cap of {HARD_CAP} requests reached")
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
    gemini.scan_context.set("harness-gemini-control")
    os.makedirs(OUT, exist_ok=True)
    by_id = {c["id"]: c for c in data.build_cases()}
    results = []
    for first, second in CASES:
        case = by_id[f"contradiction-middle-{first}-{second}"]
        text_a, text_b = case["sections"][0]["text"], case["sections"][1]["text"]
        prompt = f"{QUESTION}\n\nPassage 1:\n{text_a}\n\nPassage 2:\n{text_b}"
        before, answer, error = len(sent), "", None
        try:
            response = await gemini.post_gemini_with_retry({"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                                                            "generationConfig": {"temperature": 0, "seed": 7}})
            response.raise_for_status()
            answer = model_text(response.text)
        except Exception as exc:
            error = f"{type(exc).__name__}"
        quotes = [q.strip() for q in re.findall(r'["“]([^"“”\n]{12,})["”]', answer)]
        sentence = case["inserted"].rstrip(".")
        row = {"pair": [first, second], "requests": len(sent) - before, "error": error, "inserted_sentence": case["inserted"],
               "answers_yes": answer.lstrip(" *#\n").lower().startswith("yes"),
               "quotes_inserted_sentence_verbatim": sentence in answer,
               "quoted_strings": len(quotes), "quoted_strings_verbatim_in_a_passage": sum(q.rstrip(".") in text_a or q.rstrip(".") in text_b for q in quotes),
               "answer": answer}
        row["caught"] = row["answers_yes"] and row["quotes_inserted_sentence_verbatim"]
        results.append(row)
        print(json.dumps(row, ensure_ascii=False))
    summary = {"caught": sum(r["caught"] for r in results), "of": len(results),
               "answered_yes": sum(r["answers_yes"] for r in results),
               "quoted_the_inserted_sentence_verbatim": sum(r["quotes_inserted_sentence_verbatim"] for r in results),
               "requests_sent": len(sent), "statuses": [str(e.get("status")) for e in log]}
    json.dump({"summary": summary, "cases": results, "requests": log}, open(os.path.join(OUT, "gemini_control.json"), "w", encoding="utf-8"), indent=1)
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default="")
    asyncio.run(main(parser.parse_args().env_file))
