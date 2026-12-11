"""Tuning harness for the scoring profiles. Prints tables and stops: it sets NO default and changes no code path of the product.

    python -m scripts.tuning_harness.harness            (from the repo root, with the real model: set V7_WEIGHTS_PATH)

What it does (Step 4 of the scoring-profiles work). All text is invented (see data.py).
  1. Builds the seeded-defect cases (3 types x 3 positions x 14 cross pairs, plus clean copies) and a fixed-seed tuning / held-out split.
  2. Measures every case at two levels, for the profile sets default, numbers_v2, skim_v1 and all:
       (i)  head level:  the relevant head's score falls by at least DROP_THRESHOLD below the clean variant of the same pair;
       (ii) end to end:  the report holds a finding whose quote includes the inserted text. This level runs the product's FIXED RULES
            (headcount, statistics, number-as-words, significance and, when on, numbers_v2) and NOT Gemini, which is not called here.
            Topic drift and contradictions are the AI review's job, so they cannot be caught at this level and the table says so.
  3. Runs a small grid over window size, step, m and percentile on the TUNING set only (nothing is selected from it), then reports the
     placeholder setting and the default on the held-out set. Detection is reported per defect type, never pooled, with bootstrap intervals,
     false alarms on clean copies, windows scored, seconds and peak memory.
Nothing is set as a default.
"""
import copy
import json
import os
import sys
import time
from collections import defaultdict
from typing import Dict, List, Optional

# ---- thresholds, written BEFORE the first run and never tuned ----------------------------------------------------------------
DROP_THRESHOLD = 0.05   # a head "detects" a defect when it is at least this far below the same pair's clean variant (placeholder, untuned)
FLAG_THRESHOLD = 0.50   # a head "flags" a pair when it is below this (the pipeline's own CHECK_PASS_AT); used for clean-copy false alarms
PROFILE_SETS = {"default": [], "numbers_v2": ["numbers_v2"], "skim_v1": ["skim_v1"],
                "all": ["applicability_v1", "numbers_v2", "skim_v1"]}
GRID = {"window": [100, 170], "step_ratio": [0.5, 1.0], "m": [1, 3, 5], "percentile": [0, 10]}   # a small grid, not a search for a winner
HEADS = ("numeric_consistency", "objectives_alignment", "claim_support")

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
OUT = os.path.join(HERE, "output")
os.environ.setdefault("V7_WEIGHTS_PATH", "C:/Users/Sheena/resync_backend/models/v7_final_model.pt")
sys.path.insert(0, REPO)
os.chdir(REPO)

from scripts.tuning_harness import data, stats   # noqa: E402
from services import numbers_v2, v7_logic, v7_scan   # noqa: E402


def peak_mb() -> Optional[float]:
    """Peak working set of this process in MB (Windows). Process-wide and never decreases, so read it after each step."""
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        info = PMC()
        info.cb = ctypes.sizeof(info)
        fn = ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        fn(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(info), info.cb)
        return round(info.PeakWorkingSetSize / 1e6, 1)
    except Exception:
        return None


class Runner:
    """Scores sections with the real model under a profile set, remembering results so nothing is scored twice."""

    def __init__(self):
        self.memo: Dict[tuple, dict] = {}
        v7_logic.get_model()   # loaded once, outside every timing

    def heads(self, sections: List[dict], skim_on: bool, params: Optional[dict] = None) -> dict:
        key = (json.dumps([s["text"] for s in sections]), skim_on, json.dumps(params, sort_keys=True))
        if key in self.memo:
            return self.memo[key]
        saved = {name: getattr(v7_logic, name) for name in ("SKIM_WINDOW_WORDS", "SKIM_STEP_WORDS", "SKIM_M", "SKIM_PERCENTILE")}
        if params:
            v7_logic.SKIM_WINDOW_WORDS, v7_logic.SKIM_STEP_WORDS = params["window"], max(1, int(params["window"] * params["step_ratio"]))
            v7_logic.SKIM_M, v7_logic.SKIM_PERCENTILE = params["m"], params["percentile"]
        os.environ["SCORING_PROFILES"] = "skim_v1" if skim_on else ""
        start = time.time()
        result = v7_logic.analyze_manuscript([{"name": s["name"], "text": s["text"]} for s in sections])
        seconds = time.time() - start
        for name, value in saved.items():
            setattr(v7_logic, name, value)
        pair = result["pairs"][0] if result["pairs"] else None
        out = {"pair": pair, "scores": pair["scores"] if pair else None, "seconds": seconds,
               "windows_scored": (result.get("skim") or {}).get("windows_scored", 1 if pair else 0),
               "coverage": (result.get("skim") or {}).get("coverage")}
        self.memo[key] = out
        return out

    def quotes(self, sections: List[dict], heads: dict, numbers_on: bool) -> List[str]:
        """The quotes of the findings the product's fixed rules would put in the report (no Gemini)."""
        if not heads["pair"]:
            return []
        os.environ["SCORING_PROFILES"] = "numbers_v2" if numbers_on else ""
        sections = copy.deepcopy(sections)
        roles = {s["name"]: s["role"] for s in sections}
        flow = v7_scan.assemble_flow(sections, [{"index_a": 0, "index_b": 1, "scores": heads["scores"]}])
        v7_scan.apply_figure_conflicts(flow, sections)
        v7_scan.apply_stat_conflicts(flow, sections)
        v7_scan.apply_words_digits_conflicts(flow, sections)
        v7_scan.apply_significance_conflicts(flow, sections)
        v7_scan.apply_nonsignificant_claim_conflicts(flow, sections)
        if numbers_on:
            numbers_v2.apply_numbers_v2(flow, sections, roles)
        explanation = flow[0]["explanation"] or {}
        return [item.get("quote") or "" for item in explanation.get("highlighted_inconsistencies", [])]


def caught(quotes: List[str], inserted: str) -> bool:
    return any(q and (q in inserted or inserted in q) for q in quotes)


def measure(runner: Runner, cases: List[dict], profile_sets: Dict[str, List[str]], params: Optional[dict] = None) -> List[dict]:
    """One row per case and profile set: head level and end to end."""
    rows = []
    for case in cases:
        for name, profiles in profile_sets.items():
            skim_on = "skim_v1" in profiles
            got = runner.heads(case["sections"], skim_on, params if skim_on else None)
            row = {"id": case["id"], "profile": name, "clean": case["clean"], "type": case["type"], "position": case["position"],
                   "windows_scored": got["windows_scored"], "seconds": got["seconds"], "coverage": got["coverage"]}
            if case["clean"]:
                row["flagged_heads"] = [h for h in HEADS if got["scores"] and got["scores"][h] < FLAG_THRESHOLD]
                row["report_findings"] = len(runner.quotes(case["sections"], got, "numbers_v2" in profiles))
            else:
                reference = runner.heads(case["clean_sections"], skim_on, params if skim_on else None)
                head = case["subpart"]
                drop = (reference["scores"][head] - got["scores"][head]) if got["scores"] and reference["scores"] else None
                row["head_drop"] = drop
                row["head_detected"] = bool(drop is not None and drop >= DROP_THRESHOLD)
                row["e2e_detected"] = caught(runner.quotes(case["sections"], got, "numbers_v2" in profiles), case["inserted"])
            rows.append(row)
    return rows


def pct(x: Optional[float]) -> str:
    return "  n/a" if x is None else f"{100 * x:4.0f}%"


def detection_table(rows: List[dict], level: str) -> str:
    key = "head_detected" if level == "head" else "e2e_detected"
    profiles = list(dict.fromkeys(r["profile"] for r in rows))
    lines = [f"{'type':14}{'position':9}" + "".join(f"{p:>12}" for p in profiles) + "      (cases per cell)"]
    for kind in data.TYPES:
        for position in data.POSITIONS:
            cells = []
            for p in profiles:
                chosen = [r[key] for r in rows if not r["clean"] and r["type"] == kind and r["position"] == position and r["profile"] == p]
                cells.append(pct(stats.rate(chosen)))
            n = len([r for r in rows if not r["clean"] and r["type"] == kind and r["position"] == position and r["profile"] == profiles[0]])
            lines.append(f"{kind:14}{position:9}" + "".join(f"{c:>12}" for c in cells) + f"      {n}")
    return "\n".join(lines)


def false_alarms(rows: List[dict]) -> Dict[str, dict]:
    out = {}
    for p in dict.fromkeys(r["profile"] for r in rows):
        clean = [r for r in rows if r["clean"] and r["profile"] == p]
        flagged = [bool(r["flagged_heads"]) for r in clean]
        out[p] = {"clean_copies": len(clean), "any_head_flagged": stats.rate(flagged),
                  "report_finding": stats.rate([r["report_findings"] > 0 for r in clean])}
    return out


def grid_settings() -> List[dict]:
    return [{"window": w, "step_ratio": s, "m": m, "percentile": q} for w in GRID["window"] for s in GRID["step_ratio"]
            for m in GRID["m"] for q in GRID["percentile"]]


def by_type(rows: List[dict]) -> Dict[str, dict]:
    """Head-level detection for each defect type on its own (never pooled), with a bootstrap 95% interval."""
    out = {}
    for kind in data.TYPES:
        flags = [r["head_detected"] for r in rows if not r["clean"] and r["type"] == kind]
        out[kind] = {"detection": stats.rate(flags), "ci": list(stats.bootstrap_ci(flags)), "cases": len(flags)}
    return out


def evaluate_setting(runner: Runner, cases: List[dict], params: dict) -> dict:
    v7_logic._EMBED_CACHE.clear()   # every setting starts with a cold cache, so its seconds are comparable
    runner.memo.clear()
    rows = measure(runner, cases, {"skim_v1": ["skim_v1"]}, params)
    alarms = [bool(r["flagged_heads"]) for r in rows if r["clean"]]
    return {"params": params, "types": by_type(rows), "false_alarm": stats.rate(alarms), "false_alarm_ci": list(stats.bootstrap_ci(alarms)),
            "clean_cases": len(alarms), "windows_scored_mean": sum(r["windows_scored"] for r in rows) / len(rows),
            "seconds_total": round(sum(r["seconds"] for r in rows), 2), "coverage_mean": sum((r["coverage"] or 0) for r in rows) / len(rows),
            "peak_mb_after": peak_mb()}


def interval(cell: dict) -> str:
    return f"{pct(cell['detection']).strip()} [{pct(cell['ci'][0]).strip()}-{pct(cell['ci'][1]).strip()}]"


def main(quick: bool = False) -> None:
    os.makedirs(OUT, exist_ok=True)
    cases = data.build_cases()
    splits = data.split(cases)
    json.dump(splits, open(os.path.join(OUT, "split.json"), "w"), indent=1)
    json.dump(cases, open(os.path.join(OUT, "cases.json"), "w"), indent=1)
    by_id = {c["id"]: c for c in cases}
    tuning = [by_id[i] for i in splits["tuning"]]
    held = [by_id[i] for i in splits["held_out"]]
    if quick:
        cases, tuning, held = cases[:12], tuning[:6], held[:6]
    runner = Runner()
    report = [f"Seeded-defect harness. ALL TEXT IS INVENTED. {len(cases)} cases ({sum(c['clean'] for c in cases)} clean copies). "
              f"Thresholds fixed before running: head drop >= {DROP_THRESHOLD}, flagged below {FLAG_THRESHOLD}. Skim parameters at their placeholders.",
              f"Split (fixed seeds {data.SPLIT_SEED}): tuning {len(tuning)} cases, held-out {len(held)} cases."]
    v7_logic._EMBED_CACHE.clear()
    t0 = time.time()
    rows = measure(runner, cases, PROFILE_SETS)
    report += ["", "== (i) HEAD LEVEL: relevant head falls by >= DROP_THRESHOLD against the clean variant (all cases) ==", detection_table(rows, "head"),
               "", "== (ii) END TO END: a report finding quotes the inserted text. FIXED RULES ONLY, Gemini is NOT run here ==", detection_table(rows, "e2e"),
               "", "== False alarms on clean copies ==", json.dumps(false_alarms(rows), indent=1),
               "", f"Cost of this block: {round(time.time() - t0, 1)} s, peak memory {peak_mb()} MB"]
    cost = defaultdict(lambda: {"n": 0, "windows": 0, "seconds": 0.0})
    for r in rows:
        cost[r["profile"]]["n"] += 1
        cost[r["profile"]]["windows"] += r["windows_scored"]
        cost[r["profile"]]["seconds"] += r["seconds"]
    report += ["Windows scored per pair and seconds per pair (model time only, cached results counted once):"] + [
        f"  {p:11} windows/pair {v['windows'] / v['n']:.2f}   seconds/pair {v['seconds'] / v['n']:.3f}" for p, v in cost.items()]

    grid = [evaluate_setting(runner, tuning, p) for p in (grid_settings()[:2] if quick else grid_settings())]
    report += ["", "== GRID on the TUNING set, head level, detection PER DEFECT TYPE (listed in grid order, nothing ranked or selected) ==",
               f"{'window':>7}{'step':>6}{'m':>3}{'pct':>5}" + "".join(f"{k:>15}" for k in data.TYPES)
               + f"{'false alarm':>13}{'win/pair':>9}{'seconds':>9}{'coverage':>9}"]
    for g in grid:
        p = g["params"]
        report.append(f"{p['window']:7}{p['step_ratio']:6}{p['m']:3}{p['percentile']:5}" + "".join(f"{pct(g['types'][k]['detection']):>15}" for k in data.TYPES)
                      + f"{pct(g['false_alarm']):>13}{g['windows_scored_mean']:9.2f}{g['seconds_total']:9.1f}{g['coverage_mean']:9.2f}")
    placeholder = {"window": v7_logic.SKIM_WINDOW_WORDS, "step_ratio": round(v7_logic.SKIM_STEP_WORDS / v7_logic.SKIM_WINDOW_WORDS, 2),
                   "m": v7_logic.SKIM_M, "percentile": v7_logic.SKIM_PERCENTILE}
    skim = evaluate_setting(runner, held, placeholder)
    default_rows = measure(runner, held, {"default": []})
    default_types = by_type(default_rows)
    default_alarm = [bool(r["flagged_heads"]) for r in default_rows if r["clean"]]
    report += ["", f"== HELD-OUT set, head level, per defect type (bootstrap 95% intervals). Skim at its untuned placeholders {placeholder} ==",
               f"{'type':16}{'cases':>6}{'default':>20}{'skim_v1':>20}"]
    for kind in data.TYPES:
        report.append(f"{kind:16}{default_types[kind]['cases']:6}{interval(default_types[kind]):>20}{interval(skim['types'][kind]):>20}")
    report += [f"false alarm on {skim['clean_cases']} held-out clean copies: default {pct(stats.rate(default_alarm)).strip()}, "
               f"skim_v1 {pct(skim['false_alarm']).strip()} [{pct(skim['false_alarm_ci'][0]).strip()}-{pct(skim['false_alarm_ci'][1]).strip()}]",
               "", "NO DEFAULT HAS BEEN SET. The skim parameters stay at their untuned placeholders; you choose the target and the setting."]
    text = "\n".join(report)
    open(os.path.join(OUT, "tables.txt"), "w", encoding="utf-8").write(text)
    json.dump({"rows": rows, "grid": grid, "held_out_skim": skim, "held_out_default": default_types}, open(os.path.join(OUT, "results.json"), "w"), indent=1, default=str)
    from scripts.tuning_harness import expert_ratings
    print(text)
    print()
    expert_ratings.run(os.path.join(HERE, "expert_ratings.csv"), os.path.join(OUT, "system_scores.json"))


if __name__ == "__main__":
    main(quick="--quick" in sys.argv)
