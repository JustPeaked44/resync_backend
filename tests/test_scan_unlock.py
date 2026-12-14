import asyncio
import json
import threading
import time
import pytest
from fastapi import HTTPException

import main
from services import credits


def test_two_concurrent_unlocks_charge_once(monkeypatch):
    state = {"owner": "user", "balance": 1, "unlocked": False, "charges": 0}
    lock = threading.Lock()

    class Request:
        def __init__(self, args):
            self.args = args

        def execute(self):
            with lock:
                time.sleep(0.01)
                if self.args["p_user_id"] != state["owner"]:
                    raise RuntimeError("SCAN_NOT_FOUND")
                if state["unlocked"]:
                    value = {"unlocked": True, "charged": False, "credits_remaining": state["balance"]}
                elif self.args["p_charge"] and state["balance"] == 0:
                    raise RuntimeError("INSUFFICIENT_CREDITS")
                else:
                    state["charges"] += int(self.args["p_charge"])
                    state["balance"] -= int(self.args["p_charge"])
                    state["unlocked"] = True
                    value = {"unlocked": True, "charged": bool(self.args["p_charge"]),
                             "credits_remaining": state["balance"]}
                return type("Response", (), {"data": value})()

    class DB:
        def rpc(self, name, args):
            assert name == "unlock_scan_report" and args["p_analysis_run_id"] == "scan"
            return Request(args)

    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", DB)
    monkeypatch.setattr(credits, "CREDITS_ENABLED", True)

    async def pair():
        return await asyncio.gather(main.unlock_scan("scan", "user"), main.unlock_scan("scan", "user"))

    responses = asyncio.run(pair())
    assert sorted(response["charged"] for response in responses) == [False, True]
    assert [response["credits_remaining"] for response in responses] == [0, 0]
    assert state == {"owner": "user", "balance": 0, "unlocked": True, "charges": 1}
    assert asyncio.run(main.unlock_scan("scan", "user")) == {
        "unlocked": True, "charged": False, "credits_remaining": 0}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.unlock_scan("scan", "other"))
    assert exc.value.status_code == 404

    state["unlocked"] = False
    denied = asyncio.run(main.unlock_scan("scan", "user"))
    assert denied.status_code == 402
    assert json.loads(denied.body) == {
        "detail": "Not enough credits to unlock this report.", "credits_remaining": 0}
    assert state["charges"] == 1


def test_unlock_kill_switch_does_not_charge(monkeypatch):
    called = {}

    class Request:
        def execute(self):
            return type("Response", (), {"data": {"unlocked": True, "charged": False,
                                                   "credits_remaining": 0}})()

    class DB:
        def rpc(self, name, args):
            called.update(args)
            return Request()

    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", DB)
    monkeypatch.setattr(credits, "CREDITS_ENABLED", False)
    assert asyncio.run(main.unlock_scan("scan", "user")) == {
        "unlocked": True, "charged": False, "credits_remaining": 0}
    assert called == {"p_user_id": "user", "p_analysis_run_id": "scan", "p_charge": False}


def _failing_db(message):
    class Request:
        def execute(self):
            raise RuntimeError(message)

    class DB:
        def rpc(self, name, args):
            return Request()

    return DB


def test_unlocking_a_scan_that_is_still_running_is_a_409(monkeypatch):
    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", _failing_db("SCAN_NOT_READY"))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.unlock_scan("scan", "user"))
    assert exc.value.status_code == 409


def test_an_unexpected_database_error_is_a_503_not_a_charge(monkeypatch):
    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", _failing_db("connection reset"))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.unlock_scan("scan", "user"))
    assert exc.value.status_code == 503


# ---- buying credits: a checkout that is never confirmed adds nothing ----------------------------------------------

class _Table:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.row, self.change = db, name, {}, None, None

    def select(self, *_):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def insert(self, row):
        self.row = row
        return self

    def update(self, change):
        self.change = change
        return self

    def order(self, *_, **__):
        return self

    def limit(self, *_):
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.name, [])
        if self.row is not None:
            rows.append(dict(self.row))
            return type("R", (), {"data": [self.row]})()
        found = [row for row in rows if all(row.get(k) == v for k, v in self.filters.items())]
        for row in found:
            row.update(self.change or {})
        return type("R", (), {"data": found})()


def test_the_old_credits_enabled_setting_no_longer_turns_credits_off(monkeypatch):
    import importlib
    monkeypatch.setenv("CREDITS_ENABLED", "false")
    monkeypatch.delenv("CREDITS_UNLIMITED_FOR_TESTING", raising=False)
    assert importlib.reload(credits).CREDITS_ENABLED is True
    monkeypatch.setenv("CREDITS_UNLIMITED_FOR_TESTING", "true")
    assert importlib.reload(credits).CREDITS_ENABLED is False
    monkeypatch.delenv("CREDITS_UNLIMITED_FOR_TESTING")
    importlib.reload(credits)


def _report_db(monkeypatch, row, calls):
    class Query:
        def select(self, *_): return self
        def eq(self, *_): return self
        def execute(self): return type("Response", (), {"data": [row] if row else []})()

    class DB:
        def table(self, name): return Query()
        def rpc(self, name, args):
            calls.append(args)
            return type("Request", (), {"execute": lambda self: type("Response", (), {"data": {"unlocked": True, "charged": True, "credits_remaining": 0}})()})()

    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", DB)
    monkeypatch.setattr(credits, "CREDITS_ENABLED", True)


def test_a_report_with_no_recommendations_is_not_unlocked_or_charged(monkeypatch):
    calls = []
    _report_db(monkeypatch, {main.RUN_RESULT: {"recommendations": [{"recommended_revision": " "}, {}]}, "analysis_run_is_unlocked": False}, calls)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.unlock_scan("scan", "user"))
    assert exc.value.status_code == 409 and exc.value.detail == main.EMPTY_REPORT_MESSAGE
    assert calls == []   # the credit RPC was never called


def test_a_report_with_no_recommendations_still_unlocks_the_rest_of_the_manuscript_and_its_citations(monkeypatch):
    """2026-11-29: a 100-score report hid 27 sections and 52 citations, but unlocking was refused as "nothing to pay for"."""
    for hidden in ({"manuscript_sections": [{"name": "abstract"}, {"name": "methods"}]}, {"citations": [{"text": "Smith (2020)"}]}):
        calls = []
        _report_db(monkeypatch, {main.RUN_RESULT: {"recommendations": [], **hidden}, "analysis_run_is_unlocked": False}, calls)
        assert asyncio.run(main._nothing_to_unlock("scan", "user")) is False


def test_a_report_with_a_recommendation_or_already_unlocked_still_unlocks(monkeypatch):
    calls = []
    _report_db(monkeypatch, {main.RUN_RESULT: {"recommendations": [{"recommended_revision": "Rewrite the aim."}]}, "analysis_run_is_unlocked": False}, calls)
    assert asyncio.run(main.unlock_scan("scan", "user"))["charged"] is True
    _report_db(monkeypatch, {main.RUN_RESULT: {"recommendations": []}, "analysis_run_is_unlocked": True}, calls)
    assert asyncio.run(main.unlock_scan("scan", "user"))["unlocked"] is True   # already unlocked: the normal path answers
    assert len(calls) == 2


def test_an_unreadable_row_never_blocks_the_unlock(monkeypatch):
    calls = []
    _report_db(monkeypatch, None, calls)
    assert asyncio.run(main.unlock_scan("scan", "user"))["unlocked"] is True
