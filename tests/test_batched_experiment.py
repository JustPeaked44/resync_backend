import asyncio
import json
import os

import pytest

from scripts.tuning_harness import batched_experiment as be
from scripts.tuning_harness import labelled_pairs as lp
from scripts.tuning_harness.experiment_key import OTHER_KEY_VARIABLES
from services import gemini

KEY_VARIABLES = ("GEMINI_API_KEY", *OTHER_KEY_VARIABLES)


def fake_items(batches):
    """Stands in for the local model: fixed scores, no weights needed."""
    scores = dict.fromkeys(("overall_coherence", "numeric_consistency", "objectives_alignment", "claim_support", "methodology_fit",
                            "pair_weight", "pair_score"), 0.65) | {"numeric_applicable": True}
    items = {p["pair_id"]: {"id": p["order"], "role_a": p["section_a"], "text_a": p["text_a"], "role_b": p["section_b"],
                            "text_b": p["text_b"], "scores": scores, "culprits_a": [], "culprits_b": [], "adjacent": False}
             for b in batches for p in b["pairs"]}
    return items, {b["paper"]: None for b in batches}


def write_labels(folder, drop=()):
    paths = []
    for name in ("first.csv", "second.csv"):
        rows = ["pair_id,label"] + [f"{p['pair_id']},{'unsure' if p['pair_id'] in drop else 'yes' if p['contradiction'] else 'no'}"
                                    for p in lp.build_pairs()]
        (folder / name).write_text("\n".join(rows), encoding="utf-8")
        paths.append(str(folder / name))
    return paths


@pytest.fixture
def no_network(monkeypatch):
    """Fails the test if anything is sent, and restores the key variables and limiter settings afterwards."""
    async def refuse(payload, key):
        raise AssertionError("a request was sent")
    monkeypatch.setattr(gemini, "_send", refuse)
    for name in (*KEY_VARIABLES, "GEMINI_RPM", "SCORING_PROFILES"):
        monkeypatch.setenv(name, os.environ.get(name, ""))


def test_batches_hold_up_to_six_mixed_pairs_of_one_paper():
    batches = be.build_batches(lp.build_pairs())
    assert batches == be.build_batches(lp.build_pairs())
    assert [len(b["pairs"]) for b in batches] == [6, 6, 6, 6, 6, 6, 4]
    assert sorted(p["pair_id"] for b in batches for p in b["pairs"]) == sorted(p["pair_id"] for p in lp.build_pairs())
    for batch in batches:
        assert {p["paper"] for p in batch["pairs"]} == {batch["paper"]}
        assert {p["contradiction"] for p in batch["pairs"]} == {True, False}
        assert len({p["order"] for p in batch["pairs"]}) == len(batch["pairs"])
    assert be.request_count(batches, ["a", "b", "c"]) == {"first_pass": 42, "second_review_at_most": 28, "total_at_most": 70}
    assert be.request_count(batches, ["a", "b", "c", "d"])["total_at_most"] == 98


def test_only_kept_pairs_are_batched(tmp_path):
    dropped = [p["pair_id"] for p in lp.build_pairs() if p["paper"] == "tutoring"]
    kept = be.kept_pairs(write_labels(tmp_path, drop=dropped))
    assert len(kept) == 36 and not {p["pair_id"] for p in kept} & set(dropped)
    assert [b["paper"] for b in be.build_batches(kept)].count("tutoring") == 0


def test_dry_run_prints_every_prompt_and_sends_nothing(no_network):
    printed = []
    count = be.main(["--with-d"], items_for=fake_items, show=printed.append)
    text = "\n".join(printed)
    assert count["first_pass"] == 56 and "DRY RUN: nothing was sent" in text and text.count("===== arm") == 28
    batches = be.build_batches(lp.build_pairs())
    prompts = be.Prompts(*fake_items(batches))
    a, b, c, d = (asyncio.run(prompts.capture(arm, batches[0])).splitlines() for arm in "abcd")

    def removed(other):
        rest = list(other)
        return [line for line in a if not (rest and line == rest[0] and rest.pop(0) is not None)]

    assert len(removed(b)) == 12 and len(removed(d)) == 6 and len(b) == len(a) - 12 and len(d) == len(a) - 6
    assert all(line.startswith(be.SCORE_LINES["b"]) for line in removed(b))
    assert all(line.startswith("Model scores") for line in removed(d))
    assert "Do these two passages contradict each other?" in "\n".join(c) and "Model scores" not in "\n".join(c)


def test_send_is_refused_without_labels_or_key(tmp_path, no_network):
    key_file = tmp_path / ".env.experiment"
    labels = write_labels(tmp_path)
    for argv in (["--send"], ["--send", "--labels", labels[0], str(tmp_path / "absent.csv")]):
        with pytest.raises(SystemExit, match="label"):
            be.main(argv + ["--key-file", str(key_file)], items_for=fake_items)
    with pytest.raises(SystemExit, match="missing"):
        be.main(["--send", "--labels", *labels, "--key-file", str(key_file)], items_for=fake_items)
    (tmp_path / "blank.csv").write_text("pair_id,label\n" + "\n".join(p["pair_id"] + "," for p in lp.build_pairs()), encoding="utf-8")
    key_file.write_text("GEMINI_API_KEY_EXPERIMENT=separate\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="blank"):
        be.main(["--send", "--labels", labels[0], str(tmp_path / "blank.csv"), "--key-file", str(key_file)], items_for=fake_items)


def test_full_run_against_a_fake_server_counts_reviews_and_never_saves_the_key(tmp_path, no_network, monkeypatch):
    """Nothing leaves the machine: _send is replaced by a server that finds the inserted sentence the first time it is asked."""
    inserted, asked, keys = {p["text_b"]: p["inserted"] for p in lp.build_pairs() if p["contradiction"]}, set(), set()

    class Answer:
        status_code = 200

        def __init__(self, text):
            self.body = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
            self.text = json.dumps(self.body)

        def json(self):
            return self.body

        def raise_for_status(self):
            pass

    async def server(payload, key):
        keys.add(key)
        prompt = payload["contents"][0]["parts"][0]["text"]
        return Answer("PAIR 1: No\nPAIR 2: Yes" if prompt.startswith(be.DIRECT_QUESTION) else json.dumps(
            {"pairs": [{"pair_id": n, "severity": "None"} for n in range(1, 13)]}))

    monkeypatch.setattr(gemini, "_send", server)
    monkeypatch.setattr(gemini, "LIMITER", gemini.CallLimiter())
    monkeypatch.setattr(be, "REQUESTS_A_MINUTE", 1000)
    monkeypatch.setattr(be, "OUT", str(tmp_path / "out"))
    key_file = tmp_path / ".env.experiment"
    key_file.write_text("GEMINI_API_KEY_EXPERIMENT=separate-key-value\n", encoding="utf-8")
    be.main(["--send", "--labels", *write_labels(tmp_path), "--key-file", str(key_file)], items_for=fake_items)
    assert keys == {"separate-key-value"}
    run = next((tmp_path / "out" / "experiment_runs").iterdir())
    log = (run / "requests.jsonl").read_text(encoding="utf-8")
    assert len(log.splitlines()) == 42 and "separate-key-value" not in log and "raw_response" in log
    results = (run / "results.json").read_text(encoding="utf-8")
    assert "separate-key-value" not in results
    summary = json.loads(results)["summary"]
    assert summary["requests_sent"] == 42 and summary["analysis"]["a1"]["caught"]["of"] == 20
    assert summary["analysis"]["c2"]["clean_false_yes"]["of"] == 20 and inserted


def test_second_review_is_the_apps_own_code_and_the_cap_stops_sending(tmp_path, no_network, monkeypatch):
    async def explain_batch(items):
        return {item: {"severity": "None"} for item in items}

    group = [{"order": n, "explanation": {"severity": s}} for n, s in enumerate(("Critical", "Moderate", "Minor"), 1)]
    review = be.load_second_review({"gemini": gemini, "asyncio": asyncio, "explain_batch": explain_batch, "EXPLAIN_TIMEOUT": 5,
                                    "batch_items": lambda g: [x["order"] for x in g]})
    asyncio.run(review(group))
    assert [g["explanation"]["severity"] for g in group] == ["Moderate", "Minor", "None"]
    assert be.wilson(0, 20)[0] == 0.0 and [round(x, 3) for x in be.wilson(10, 20)] == [0.299, 0.701] and be.wilson(0, 0) == (None, None)

    sent = []

    async def server(payload, key):
        sent.append(1)
        raise gemini.httpx.ConnectError("down")

    async def no_wait(seconds):
        pass

    limiter = gemini.CallLimiter()
    limiter.sleep = no_wait
    monkeypatch.setattr(gemini, "_send", server)
    monkeypatch.setattr(gemini, "LIMITER", limiter)
    monkeypatch.setattr(be, "REQUESTS_A_MINUTE", 1000)
    monkeypatch.setattr(be, "OUT", str(tmp_path / "out"))
    monkeypatch.setattr(be, "HARD_CAP", 5)
    monkeypatch.setattr("services.v7_explain.EXPLAIN_RETRY_PAUSE", 0)
    (tmp_path / ".env.experiment").write_text("GEMINI_API_KEY_EXPERIMENT=separate\n", encoding="utf-8")
    be.main(["--send", "--labels", *write_labels(tmp_path), "--key-file", str(tmp_path / ".env.experiment")], items_for=fake_items)
    assert len(sent) == 5
