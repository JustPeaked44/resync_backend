import asyncio
import json
import threading
import time
import pytest
from fastapi import HTTPException

import main
from services import credits
from services import payments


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


class _Wallet:
    def __init__(self):
        self.tables, self.balance, self.purchases, self.files = {}, 0, [], {}

    @property
    def storage(self):
        return self

    def from_(self, bucket):
        return self

    def upload(self, path, data, options):
        self.files[path] = data

    def remove(self, paths):
        for path in paths:
            self.files.pop(path, None)

    def table(self, name):
        return _Table(self, name)

    def rpc(self, name, args):
        wallet = self

        class Call:
            def execute(self_inner):
                if name == "get_credit_balance":
                    return type("R", (), {"data": wallet.balance})()
                assert name == "submit_instant_purchase", name
                wallet.tables.setdefault("pymt_txn", []).append({
                    "pymt_txn_id": args["p_pymt_txn_id"], "user_id": args["p_user_id"], "pymt_txn_status": "paid",
                    "pymt_txn_needs_review": True, "pymt_txn_review_state": "unreviewed", "pymt_txn_credits": args["p_credits"]})
                key = "purchase:" + args["p_pymt_txn_id"]
                if key not in wallet.purchases:
                    wallet.purchases.append(key)
                    wallet.balance += args["p_credits"]
                return type("R", (), {"data": {"status": "paid", "credited": True, "balance": wallet.balance}})()
        return Call()


@pytest.fixture
def wallet(monkeypatch):
    db = _Wallet()
    monkeypatch.setattr(credits.DatabasePersistenceService, "get_client", lambda: db)
    monkeypatch.setattr(credits, "CREDITS_ENABLED", True)
    monkeypatch.setattr(payments, "CREDITS_ENABLED", True)
    return db


RECEIPT = {"reference_number": "GC-20-20", "content_type": "image/png", "proof_data": "iVBORw0KGgo="}


def test_a_purchase_is_recorded_for_review_and_its_credits_are_added_at_once(wallet):
    result = asyncio.run(payments.payment_service.submit("user", 20, "gcash", RECEIPT))
    assert result["amount"] == 450.0 and result["status"] == "approved" and result["checkout_reference"].startswith("RS-")
    assert result["review_state"] == "unreviewed" and result["balance"] == 20
    row = wallet.tables["pymt_txn"][0]
    assert row["pymt_txn_status"] == "paid" and row["pymt_txn_needs_review"] and row["user_id"] == "user"
    assert wallet.balance == 20 and wallet.purchases == ["purchase:" + row["pymt_txn_id"]]


def test_the_price_cannot_be_chosen_by_the_buyer(wallet):
    with pytest.raises(payments.PaymentError):
        asyncio.run(payments.payment_service.submit("user", 7, "gcash", RECEIPT))   # not a package
    assert wallet.balance == 0 and wallet.tables.get("pymt_txn", []) == []


def test_gcash_and_bank_purchases_need_a_proof(wallet):
    for method in ("gcash", "bank_transfer"):
        with pytest.raises(payments.PaymentError):
            asyncio.run(payments.payment_service.submit("user", 5, method))
    assert wallet.tables.get("pymt_txn", []) == []


def test_the_endpoint_refuses_someone_elses_account(wallet):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.purchase_credits(main.PurchaseRequest(credit_amount=5, method="gcash"), x_user_id="victim",
                                          authenticated_user_id="me"))
    assert exc.value.status_code in (401, 403)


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
