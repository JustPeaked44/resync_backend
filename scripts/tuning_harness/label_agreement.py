"""Compares two labellers' filled copies of pairs_to_label.csv with each other and with the key. Sends nothing.

    python -m scripts.tuning_harness.label_agreement first_labeller.csv second_labeller.csv

Labels read: yes / no / unsure (also y, n, contradiction, consistent, ?). A blank or unreadable label stops the script, naming the rows.
A pair is KEPT when both labellers agree with the key; every other pair is listed as arguable, "unsure" included. It writes
output/labelling_key/agreement.csv and restates the request count for the kept pairs.
"""
import argparse
import csv
import io
import math
import os
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
KEY = os.path.join(HERE, "output", "labelling_key", "pairs_key.csv")
LABELS = {"yes": "yes", "y": "yes", "contradiction": "yes", "no": "no", "n": "no", "consistent": "no", "no contradiction": "no",
          "unsure": "unsure", "?": "unsure", "maybe": "unsure"}


def read_rows(path: str):
    """The rows of a CSV as Excel may save it: UTF-8 or Windows-1252, comma or semicolon."""
    data = open(path, "rb").read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    delimiter = ";" if text.split("\n", 1)[0].count(";") > text.split("\n", 1)[0].count(",") else ","
    return list(csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter))


def read_labels(path: str, ids) -> dict:
    out, bad = {}, []
    for row in read_rows(path):
        pair_id = (row.get("pair_id") or "").strip()
        if pair_id in out:
            raise SystemExit(f"{path}: pair {pair_id} appears twice.")
        raw = (row.get("label") or "").strip().lower().rstrip(".")
        out[pair_id] = LABELS.get(raw)
        if out[pair_id] is None:
            bad.append(f"{pair_id} ({raw or 'blank'})")
    if set(out) != set(ids):
        raise SystemExit(f"{path}: its pair ids do not match the key (missing {sorted(set(ids) - set(out))}, unknown {sorted(set(out) - set(ids))}).")
    if bad:
        raise SystemExit(f"{path}: unreadable or blank labels: {', '.join(bad)}")
    return out


def compare(key: dict, first: dict, second: dict) -> dict:
    """key: {pair_id: "yes"|"no"}; first, second: {pair_id: label}."""
    ids = list(key)
    rows = []
    for pair_id in ids:
        a, b, truth = first[pair_id], second[pair_id], key[pair_id]
        if a == truth == b:
            status, reason = "keep", ""
        else:
            status = "arguable"
            reason = ("a labeller is unsure" if "unsure" in (a, b) else "the labellers disagree" if a != b
                      else "both labellers disagree with the key")
        rows.append({"pair_id": pair_id, "key": truth, "labeller_1": a, "labeller_2": b, "status": status, "reason": reason})
    return {"rows": rows, "pairs": len(ids), "between": sum(first[i] == second[i] for i in ids),
            "first_with_key": sum(first[i] == key[i] for i in ids), "second_with_key": sum(second[i] == key[i] for i in ids),
            "kept": [r["pair_id"] for r in rows if r["status"] == "keep"]}


def request_count(kept_per_paper: dict) -> dict:
    """First pass: batches of up to 6 pairs of one paper x 3 arms x 2 sends. Second review (arms a and b): at most one request per paper
    with something flagged for every 10 flagged pairs."""
    first = sum(math.ceil(n / 6) for n in kept_per_paper.values()) * 3 * 2
    second = sum(math.ceil(n / 10) for n in kept_per_paper.values()) * 2 * 2
    return {"first_pass": first, "second_review_at_most": second, "total_at_most": first + second}


def main(first_path: str, second_path: str) -> None:
    key_rows = read_rows(KEY)
    key = {r["pair_id"]: ("yes" if r["contradiction"].strip().lower() == "true" else "no") for r in key_rows}
    result = compare(key, read_labels(first_path, key), read_labels(second_path, key))
    n = result["pairs"]
    print(f"Raw agreement between the labellers: {result['between']} of {n} ({100 * result['between'] / n:.0f}%)")
    print(f"Labeller 1 agrees with the key: {result['first_with_key']} of {n} ({100 * result['first_with_key'] / n:.0f}%)")
    print(f"Labeller 2 agrees with the key: {result['second_with_key']} of {n} ({100 * result['second_with_key'] / n:.0f}%)")
    info = {r["pair_id"]: r for r in key_rows}
    kept = result["kept"]
    print(f"\nKEEP ({len(kept)}; {sum(key[i] == 'yes' for i in kept)} contradiction, {sum(key[i] == 'no' for i in kept)} clean): {', '.join(kept)}")
    print(f"\nARGUABLE ({n - len(kept)}):")
    for r in result["rows"]:
        if r["status"] != "keep":
            print(f"  {r['pair_id']}  key={r['key']}  labeller1={r['labeller_1']}  labeller2={r['labeller_2']}  {r['reason']}"
                  f"  [{info[r['pair_id']]['section_a']} / {info[r['pair_id']]['section_b']}]")
    count = request_count(Counter(info[i]["paper"] for i in kept))
    print(f"\nRequests for the kept pairs: first pass {count['first_pass']}, second review at most {count['second_review_at_most']}, "
          f"total at most {count['total_at_most']}. Nothing is sent until you approve a count.")
    out = os.path.join(os.path.dirname(KEY), "agreement.csv")
    with open(out, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(result["rows"][0]))
        writer.writeheader()
        writer.writerows(result["rows"])
    print(f"Written: {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("first")
    parser.add_argument("second")
    args = parser.parse_args()
    main(args.first, args.second)
