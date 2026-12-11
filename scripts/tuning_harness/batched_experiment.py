"""Batched pair-level experiment on the 40 labelled pairs (pair_experiment_plan.md). ALL TEXT IS INVENTED.

DEFAULT IS A DRY RUN: it prints every batch prompt and the request count and sends nothing.

    python -m scripts.tuning_harness.batched_experiment                                   dry run, all 40 pairs
    python -m scripts.tuning_harness.batched_experiment --labels first.csv second.csv     dry run, kept pairs only
    python -m scripts.tuning_harness.batched_experiment --labels first.csv second.csv --send

--send is refused without both filled label files and without the experiment key (experiment_key.py; the app's key is never used).

ARMS (they differ only in the stated ablation)
  a  the production batch prompt, built by services/v7_explain.explain_batch itself and parsed by it
  b  a, with the two score-value lines removed from each pair block
  c  one direct question per pair, batched; no scores, rules or app parsing
  d  (--with-d) a, with only the per-head "Model scores" line removed
Each prompt is sent twice; send order is shuffled with a fixed seed. The second review (a, b, d) runs the code of second_opinion from
services/v7_scan.py: it is a function inside explain_flow, so it cannot be imported; its source is read from the file and run unchanged.
Differences from a real scan: pairs are batched 6 to a request in shuffled order (a scan groups them by model score, up to 10), and the
paper-objective note comes from the paper without the inserted sentence.

ANALYSIS, FIXED BEFORE ANY RESULT. Counts, not accuracy claims.
  Denominators: the kept contradiction pairs and the kept clean pairs (kept = both labellers agree with the key). An unanswered pair stays
  in the denominator, counts as neither a catch nor a false "yes", and is reported.
  Caught (a, b, d): a grade other than None after parsing and enforce_severity, with a highlighted quote that overlaps the inserted
  sentence; given before and after the second review. Caught (c): "Yes" for the pair and the inserted sentence quoted verbatim.
  False "yes" on a clean pair: any grade (a, b, d), or "Yes" (c); Critical and Moderate are also given apart from Minor.
  Per catch: grade, whether both sections were quoted, whether the key's sentence of the first section was quoted, second-review result.
  Interval: Wilson score interval, 95%, for each count, each repeat on its own (repeats are not pooled). Pairs share papers and sections,
  so they are not independent and the true uncertainty is wider than the interval.
"""
import argparse
import ast
import asyncio
import copy
import json
import math
import os
import random
import re
import time
from collections import Counter

from scripts.tuning_harness import label_agreement, labelled_pairs
from scripts.tuning_harness.experiment_key import KEY_FILE, use_experiment_key

BATCH_SIZE = 6
REPEATS = 2
HARD_CAP = 80          # requests in one run, retries included
REQUESTS_A_MINUTE = 8
SEED = 20261216
GRADED = ("Critical", "Moderate", "Minor")
SCORE_LINES = {"b": ("Model scores (0 to 1):", "Pair score for the Strong/Fair/Weak assessment (0 to 1):"), "d": ("Model scores (0 to 1):",)}
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "output")
REPO = os.path.dirname(os.path.dirname(HERE))
DIRECT_QUESTION = ("Below are numbered pairs of passages. For EACH pair, on its own, answer this question: Do these two passages contradict "
                   "each other? Quote the conflicting sentences verbatim from the text.\nStart the answer for each pair with a line of the "
                   "form PAIR n: Yes or PAIR n: No.")


class CapReached(RuntimeError):
    pass


# ---- pairs, batches, counts --------------------------------------------------------------------------------------------------

def kept_pairs(labels):
    """The pairs both labellers agree with the key on; every pair when no labels are given (dry run only)."""
    pairs = labelled_pairs.build_pairs()
    if not labels:
        return pairs
    key = {p["pair_id"]: "yes" if p["contradiction"] else "no" for p in pairs}
    result = label_agreement.compare(key, label_agreement.read_labels(labels[0], key), label_agreement.read_labels(labels[1], key))
    return [p for p in pairs if p["pair_id"] in set(result["kept"])]


def build_batches(pairs, seed: int = SEED):
    """Up to BATCH_SIZE pairs of ONE paper per batch, contradictions and clean pairs dealt evenly over a paper's batches. Each pair gets
    "order", its number within its paper, which is the pair_id the prompt shows (as a scan shows a pair's order)."""
    rng, batches = random.Random(seed), []
    for paper in labelled_pairs.PAPERS:
        mine = [dict(p) for p in pairs if p["paper"] == paper]
        if not mine:
            continue
        groups = [[p for p in mine if p["contradiction"]], [p for p in mine if not p["contradiction"]]]
        for group in groups:
            rng.shuffle(group)
        dealt = groups[0] + groups[1]
        for number, pair in enumerate(rng.sample(dealt, len(dealt)), 1):
            pair["order"] = number
        count = math.ceil(len(dealt) / BATCH_SIZE)
        for index in range(count):
            members = dealt[index::count]
            rng.shuffle(members)
            batches.append({"batch": f"{paper}-{index + 1}", "paper": paper, "pairs": members})
    return batches


def request_count(batches, arms):
    sizes = Counter()
    for batch in batches:
        sizes[batch["paper"]] += len(batch["pairs"])
    first = len(batches) * len(arms) * REPEATS
    reviewed = [a for a in arms if a != "c"]
    second = sum(math.ceil(n / 10) for n in sizes.values()) * len(reviewed) * REPEATS
    return {"first_pass": first, "second_review_at_most": second, "total_at_most": first + second}


# ---- prompts ------------------------------------------------------------------------------------------------------------------

def model_items(batches):
    """{pair_id: the item explain_batch takes}, scored by the real local model, and {paper: objective note source}."""
    from scripts.tuning_harness.harness import data   # sets the model path and the working directory
    from services import objectives, v7_logic, v7_scan
    os.environ["SCORING_PROFILES"] = ""
    items, notes = {}, {}
    for batch in batches:
        paper = labelled_pairs.PAPERS[batch["paper"]]
        whole = [data.section(role, sentences) for role, sentences in paper.items()]
        notes[batch["paper"]] = objectives.with_objective_role(whole, {s["name"]: s["role"] for s in whole})["objective"]
        for p in batch["pairs"]:
            sections = [{"name": p["section_a"], "role": p["section_a"], "text": p["text_a"]},
                        {"name": p["section_b"], "role": p["section_b"], "text": p["text_b"]}]
            rated = v7_logic.analyze_manuscript([{"name": s["name"], "text": s["text"]} for s in sections])
            pair = v7_scan.assemble_flow(sections, rated["pairs"])[0]
            items[p["pair_id"]] = {
                "id": p["order"], "role_a": p["section_a"], "text_a": p["text_a"], "role_b": p["section_b"], "text_b": p["text_b"],
                "scores": dict(pair["scores"], pair_weight=pair["pair_weight"], pair_score=pair["pair_score"],
                               numeric_applicable=pair["numeric_applicable"]),
                "culprits_a": pair["culprit_sentences"]["section_a"], "culprits_b": pair["culprit_sentences"]["section_b"],
                "adjacent": pair["adjacent"]}
    return items, notes


def ablated(arm, block):
    """The pair block of an arm: the production block, minus the arm's score lines."""
    drop = SCORE_LINES.get(arm)
    return "".join(line for line in block.splitlines(keepends=True) if not line.startswith(drop)) if drop else block


def direct_prompt(batch):
    parts = [f"PAIR {p['order']}\nPassage 1:\n{p['text_a']}\n\nPassage 2:\n{p['text_b']}" for p in batch["pairs"]]
    return DIRECT_QUESTION + "\n\n" + "\n\n".join(parts)


def parse_direct(answer: str):
    """{pair number: (said yes, that pair's part of the answer)}."""
    marks = list(re.finditer(r"PAIR\s*(\d+)\s*:?[\s*_]*\b(yes|no)\b", answer, re.I))
    return {int(m.group(1)): (m.group(2).lower() == "yes", answer[m.start():marks[i + 1].start() if i + 1 < len(marks) else len(answer)])
            for i, m in enumerate(marks)}


class Prompts:
    """Runs one arm's batch through the real builder and parser, with the arm's ablation applied in this process only."""

    def __init__(self, items, notes):
        from services import v7_explain
        self.items, self.notes, self.explain, self.block = items, notes, v7_explain, v7_explain._pair_block

    async def reviewed(self, arm, paper, items):
        self.explain._pair_block = lambda item: ablated(arm, self.block(item))
        self.explain.PAPER_OBJECTIVE.set(self.notes[paper])
        try:
            return await self.explain.explain_batch(items)
        finally:
            self.explain._pair_block = self.block

    async def capture(self, arm, batch):
        """The exact prompt of a batch, built and not sent."""
        if arm == "c":
            return direct_prompt(batch)
        seen, real = [], self.explain._generate

        async def fake(prompt, max_tokens=None):
            seen.append(prompt)
            return {"pairs": [{"pair_id": batch["pairs"][0]["order"], "severity": "None"}]}

        self.explain._generate = fake
        try:
            await self.reviewed(arm, batch["paper"], [self.items[p["pair_id"]] for p in batch["pairs"]])
        finally:
            self.explain._generate = real
        return seen[0]


# ---- the second review (services/v7_scan.py) ------------------------------------------------------------------------------------

def load_second_review(namespace: dict):
    """second_opinion exactly as written in services/v7_scan.py, run with the names it uses taken from `namespace`."""
    path = os.path.join(REPO, "services", "v7_scan.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    found = [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "second_opinion"]
    if len(found) != 1:
        raise SystemExit("Stopped: second_opinion was not found once in services/v7_scan.py; the experiment must be checked first.")
    exec(compile(ast.Module(body=found, type_ignores=[]), path, "exec"), namespace)
    return namespace["second_opinion"]


# ---- records and analysis --------------------------------------------------------------------------------------------------------

def grade(explanation, item):
    from services.v7_scan import enforce_severity
    if not explanation:
        return None
    checked = copy.deepcopy(explanation)
    enforce_severity(checked, (item["role_a"], item["role_b"]))
    return checked.get("severity")


def overlaps(quotes, sentence):
    return bool(sentence) and any(q and (q.rstrip(".") in sentence or sentence.rstrip(".") in q) for q in quotes)


def describe(explanation, item, pair):
    """What one parsed answer holds for one pair."""
    final = grade(explanation, item)
    issues = (explanation or {}).get("highlighted_inconsistencies") or []
    references = (explanation or {}).get("reference_list") or []
    quotes = [i.get("quote") or "" for i in issues]
    flagged = final in GRADED
    return {"grade": final if explanation else None, "answered": explanation is not None, "quotes": quotes if flagged else [],
            "says_yes": flagged, "caught": flagged and overlaps(quotes, pair["inserted"]),
            "both_sections_quoted": flagged and {item["role_a"], item["role_b"]} <= {x.get("section") for x in issues + references},
            "first_section_sentence_quoted": flagged and overlaps(quotes + [r.get("sentence") or "" for r in references], pair["conflicts_with"])}


def wilson(k: int, n: int):
    """95% Wilson score interval of k out of n, as (low, high); (None, None) when n is 0."""
    if not n:
        return None, None
    z, p = 1.959964, k / n
    centre, spread = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - spread) / (1 + z * z / n)), min(1.0, (centre + spread) / (1 + z * z / n))


def cell(k, n):
    low, high = wilson(k, n)
    return {"count": k, "of": n, "wilson95": None if low is None else [round(low, 3), round(high, 3)]}


def analyse(records):
    """records: one per (arm, repeat, pair) with "truth", "first" and "final" (describe()'s dicts; equal for arm c)."""
    out = {}
    for arm, repeat in sorted({(r["arm"], r["repeat"]) for r in records}):
        rows = [r for r in records if r["arm"] == arm and r["repeat"] == repeat]
        defects, clean = [r for r in rows if r["truth"]], [r for r in rows if not r["truth"]]
        entry = {"unanswered_contradiction": sum(not r["first"]["answered"] for r in defects),
                 "unanswered_clean": sum(not r["first"]["answered"] for r in clean)}
        for stage in ("first", "final"):
            suffix = "" if stage == "first" else "_after_second_review"
            entry["caught" + suffix] = cell(sum(r[stage]["caught"] for r in defects), len(defects))
            entry["clean_false_yes" + suffix] = cell(sum(r[stage]["says_yes"] for r in clean), len(clean))
            entry["clean_false_critical_or_moderate" + suffix] = cell(sum(r[stage]["grade"] in ("Critical", "Moderate") for r in clean), len(clean))
        out[f"{arm}{repeat}"] = entry
    verdicts = {}
    for r in records:
        verdicts.setdefault((r["arm"], r["pair_id"]), set()).add((r["final"]["says_yes"], r["final"]["caught"]))
    out["pairs_whose_answer_changed_between_repeats"] = dict(Counter(arm for (arm, _), seen in verdicts.items() if len(seen) > 1))
    return out


# ---- the run ----------------------------------------------------------------------------------------------------------------------

async def dry_run(batches, arms, items, notes, show=print):
    prompts = Prompts(items, notes)
    for arm in arms:
        for batch in batches:
            codes = ", ".join(f"{p['order']}={p['pair_id']}" for p in batch["pairs"])
            show(f"\n===== arm {arm} | batch {batch['batch']} | pairs {codes} | sent {REPEATS} times =====")
            show(await prompts.capture(arm, batch))
    count = request_count(batches, arms)
    show(f"\nDRY RUN: nothing was sent. Batches {len(batches)} x arms {len(arms)} x {REPEATS} sends = {count['first_pass']} first-pass requests; "
         f"second review at most {count['second_review_at_most']}; total at most {count['total_at_most']}; hard cap {HARD_CAP} with retries. "
         f"At {REQUESTS_A_MINUTE} a minute: {count['first_pass'] / REQUESTS_A_MINUTE:.0f} to {count['total_at_most'] / REQUESTS_A_MINUTE:.0f} minutes.")
    return count


async def send_run(batches, arms, items, notes, run_dir):
    from services import gemini, v7_explain, v7_scan
    os.environ["GEMINI_RPM"] = str(REQUESTS_A_MINUTE)
    os.makedirs(run_dir, exist_ok=True)
    sent, real_send, current = [], gemini._send, {}
    log = open(os.path.join(run_dir, "requests.jsonl"), "a", encoding="utf-8")

    async def capped_send(payload, key):
        if len(sent) >= HARD_CAP:
            raise CapReached(f"hard cap of {HARD_CAP} requests reached")
        sent.append(1)
        entry = dict(current, request=len(sent), prompt=payload["contents"][0]["parts"][0]["text"])
        try:
            response = await real_send(payload, key)
            entry.update(status=response.status_code, raw_response=response.text.replace(key, "[key]"))
            return response
        except Exception as exc:
            entry["status"] = type(exc).__name__
            raise
        finally:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
            log.flush()

    gemini._send = capped_send
    gemini.scan_context.set("harness-batched")
    prompts = Prompts(items, notes)
    tasks = [(arm, batch, repeat) for arm in arms for batch in batches for repeat in range(1, REPEATS + 1)]
    random.Random(SEED + 1).shuffle(tasks)
    records = {}
    for arm, batch, repeat in tasks:
        current.update(arm=arm, batch=batch["batch"], repeat=repeat, stage="first pass")
        answers, parsed = {}, {}
        room = len(sent) < HARD_CAP and not gemini.quota_blocked()
        if room and arm != "c":
            answers = await prompts.reviewed(arm, batch["paper"], [items[p["pair_id"]] for p in batch["pairs"]])
        elif room:
            for _ in range(v7_explain.EXPLAIN_ATTEMPTS):
                try:
                    response = await gemini.post_gemini_with_retry({"contents": [{"role": "user", "parts": [{"text": direct_prompt(batch)}]}],
                                                                    "generationConfig": {"temperature": 0, "seed": 7}})
                    response.raise_for_status()
                    parsed = parse_direct("".join(part.get("text", "") for part in response.json()["candidates"][0]["content"]["parts"]))
                    break
                except Exception as exc:
                    print(f"arm c {batch['batch']}: {type(exc).__name__}")
        for p in batch["pairs"]:
            if arm == "c":
                said = parsed.get(p["order"])
                yes = bool(said and said[0])
                first = {"grade": None, "answered": said is not None, "says_yes": yes, "quotes": [said[1]] if said else [],
                         "caught": yes and p["inserted"].rstrip(".") in said[1] if p["inserted"] else False, "both_sections_quoted": None,
                         "first_section_sentence_quoted": yes and p["conflicts_with"].rstrip(".") in said[1] if p["inserted"] else False}
                explanation = None
            else:
                explanation = answers.get(p["order"])
                first = describe(explanation, items[p["pair_id"]], p)
            records[(arm, repeat, p["pair_id"])] = {"arm": arm, "repeat": repeat, "pair_id": p["pair_id"], "paper": batch["paper"],
                                                    "truth": p["contradiction"], "type": p["type"], "position": p["position"], "first": first,
                                                    "final": first, "second_review": None, "explanation": explanation, "pair": p}

    # the second review: the flagged pairs of one paper, one arm and one repeat, weakest model score first, up to BATCH_MAX at a time
    reviews = sorted({(r["arm"], r["paper"], r["repeat"]) for r in records.values() if (r["explanation"] or {}).get("severity") in GRADED})
    random.Random(SEED + 2).shuffle(reviews)
    for arm, paper, repeat in reviews:
        mine = [r for r in records.values() if (r["arm"], r["paper"], r["repeat"]) == (arm, paper, repeat)
                and (r["explanation"] or {}).get("severity") in GRADED]
        if len(sent) >= HARD_CAP or gemini.quota_blocked():
            for r in mine:
                r["second_review"] = "not run (cap or quota)"
            continue
        current.update(arm=arm, batch=paper, repeat=repeat, stage="second review")
        by_order = {r["pair"]["order"]: items[r["pair_id"]] for r in mine}
        answered = {}

        async def review_batch(group_items):
            result = await prompts.reviewed(arm, paper, group_items)
            answered.update(result)
            return result

        second_opinion = load_second_review({"gemini": gemini, "asyncio": asyncio, "explain_batch": review_batch,
                                             "EXPLAIN_TIMEOUT": v7_scan.EXPLAIN_TIMEOUT,
                                             "batch_items": lambda group: [by_order[x["order"]] for x in group]})
        flagged = [{"order": r["pair"]["order"], "explanation": copy.deepcopy(r["explanation"]),
                    "scores": by_order[r["pair"]["order"]]["scores"]} for r in mine]
        flagged.sort(key=lambda x: x["scores"]["overall_coherence"])
        for start in range(0, len(flagged), v7_scan.BATCH_MAX):
            await second_opinion(flagged[start:start + v7_scan.BATCH_MAX])
        after = {x["order"]: x["explanation"] for x in flagged}
        for r in mine:
            order, explanation = r["pair"]["order"], after[r["pair"]["order"]]
            r["final"] = describe(explanation, items[r["pair_id"]], r["pair"])
            second = answered.get(order)
            r["second_review"] = ("no answer: stands" if second is None else "found again: stands" if second["severity"] != "None"
                                  else "not found: removed" if explanation.get("severity") == "None" else "not found: lowered one grade")
    log.close()
    rows = [{k: v for k, v in r.items() if k not in ("explanation", "pair")} for r in records.values()]
    summary = {"requests_sent": len(sent), "hard_cap": HARD_CAP, "analysis": analyse(rows)}
    json.dump({"summary": summary, "records": rows}, open(os.path.join(run_dir, "results.json"), "w", encoding="utf-8"), indent=1)
    print("Counts, not accuracy claims.")
    print(json.dumps(summary, indent=1))
    for r in rows:
        if r["first"]["caught"]:
            print(f"catch  arm {r['arm']}{r['repeat']}  {r['pair_id']}  grade {r['first']['grade']}  both sections quoted "
                  f"{r['first']['both_sections_quoted']}  second review: {r['second_review'] or 'none for this arm'}")
    print(f"Saved in {run_dir}")


def main(argv=None, items_for=model_items, show=print):
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--labels", nargs=2, metavar=("FIRST", "SECOND"))
    parser.add_argument("--with-d", action="store_true")
    parser.add_argument("--key-file", default=KEY_FILE)
    args = parser.parse_args(argv)
    if args.send:
        if not args.labels or not all(os.path.isfile(path) for path in args.labels):
            raise SystemExit("Stopped: --send needs --labels with both filled label files. Nothing was sent.")
        use_experiment_key(args.key_file)   # raises when there is none; the app's key is never used
    batches = build_batches(kept_pairs(args.labels))
    if not batches:
        raise SystemExit("Stopped: no pair is kept.")
    arms = ["a", "b", "c"] + (["d"] if args.with_d else [])
    items, notes = items_for(batches)
    if not args.send:
        if not args.labels:
            show("No label files: showing ALL 40 pairs. A run uses only the pairs both labellers agree with the key on.")
        return asyncio.run(dry_run(batches, arms, items, notes, show))
    from services import gemini
    real_send = gemini._send
    try:
        asyncio.run(send_run(batches, arms, items, notes, os.path.join(OUT, "experiment_runs", time.strftime("%Y%m%d-%H%M%S"))))
    finally:
        gemini._send = real_send


if __name__ == "__main__":
    main()
