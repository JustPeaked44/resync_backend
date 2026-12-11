"""Instant credits, administrator review and the transactions overview, with a fake database client.

These check the routes, the service and the Philippine-day rules. The SQL itself (the credits, the reversal, the unique reference
numbers) is checked on a real PostgreSQL by test_payment_review_db.py, which needs pgserver and is skipped without it."""
import asyncio
import base64
import re
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import Header
from fastapi.testclient import TestClient

import main
from services import payments
from services.payments import PaymentError, payment_service

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"receipt" * 8).decode()
ADMIN = "00000000-0000-4000-8000-0000000000a1"
STUDENT = "00000000-0000-4000-8000-0000000000b2"
TXN = "11111111-1111-4111-8111-111111111111"


class FakeQuery:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.in_filters = db, name, {}, {}

    def select(self, *_, **__):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def in_(self, column, values):
        self.in_filters[column] = {str(v) for v in values}
        return self

    def order(self, *_, **__):
        return self   # rows are kept newest first by the tests

    def limit(self, *_):
        return self

    def execute(self):
        rows = [row for row in self.db.tables[self.name]
                if all(str(row.get(k)) == str(v) for k, v in self.filters.items())
                and all(str(row.get(k)) in values for k, values in self.in_filters.items())]
        return type("R", (), {"data": [dict(row) for row in rows]})()


class FakeDB:
    """Tables as lists of rows; RPCs recorded, each answered by a programmed value or a function of the parameters."""

    def __init__(self):
        self.tables = {"pymt_txn": [], "user": [], "payment_audit": [], "admin_user": []}
        self.calls, self.answers, self.files, self.fail_upload = [], {}, {}, False

    def table(self, name):
        return FakeQuery(self, name)

    def rpc(self, name, params):
        self.calls.append((name, params))
        answer = self.answers.get(name)

        def execute():
            if isinstance(answer, Exception):
                raise answer
            return type("R", (), {"data": answer(params) if callable(answer) else answer})()
        return type("Call", (), {"execute": staticmethod(execute)})()

    @property
    def storage(self):
        return self

    def from_(self, bucket):
        assert bucket == "payment-proofs"
        return self

    def upload(self, path, data, options):
        if self.fail_upload:
            raise RuntimeError("storage is down")
        self.files[path] = data

    def download(self, path):
        return self.files[path]

    def remove(self, paths):
        for path in paths:
            self.files.pop(path, None)


def purchase_row(txn, created, status="paid", credits=5, review="confirmed", reversed_=0, user=STUDENT, reference=None,
                 reviewed_by=None, reason=None):
    return {"pymt_txn_id": txn, "user_id": user, "pymt_txn_status": status, "pymt_txn_credits": credits,
            "pymt_txn_amount": credits * 25.0, "pymt_txn_provider": "gcash" if reference else "card",
            "pymt_txn_created_at": created, "pymt_txn_review_state": review, "pymt_txn_credits_reversed": reversed_,
            "pymt_txn_proof_reference": reference, "pymt_txn_proof_payer_name": None, "pymt_txn_proof_file_path": None,
            "pymt_txn_reviewed_at": created if reviewed_by else None, "pymt_txn_reviewed_by": reviewed_by,
            "pymt_txn_reject_reason": reason}


@pytest.fixture
def api(monkeypatch):
    db = FakeDB()
    db.tables["admin_user"].append({"user_id": ADMIN})
    db.tables["user"] += [{"user_id": ADMIN, "user_first_name": "Ana", "user_last_name": "Admin", "user_email": "admin@x.test"},
                          {"user_id": STUDENT, "user_first_name": "Ben", "user_last_name": "Student", "user_email": "student@x.test"}]
    monkeypatch.setattr(payments.DatabasePersistenceService, "get_client", lambda: db)
    monkeypatch.setattr(payments, "CREDITS_ENABLED", True)
    monkeypatch.setenv("SIMULATED_PAYMENTS_ENABLED", "true")

    async def signed_in(authorization: str = Header(None)):
        if not authorization:
            raise main.HTTPException(status_code=401, detail="Sign in.")
        return authorization.removeprefix("Bearer ")

    main.app.dependency_overrides[main.get_authenticated_user_id] = signed_in
    client = TestClient(main.app)

    def call(method, path, user, **kwargs):
        headers = {"Authorization": f"Bearer {user}", "X-User-Id": user} if user else {}
        return client.request(method, path, headers=headers, **kwargs)

    yield type("Api", (), {"db": db, "call": call})
    main.app.dependency_overrides.clear()


# ----------------------------------------------------------------------------------------------------------------------------
# Every admin route refuses a student with 403.
# ----------------------------------------------------------------------------------------------------------------------------
ADMIN_ROUTES = [
    ("GET", "/api/admin/overview", None),
    ("GET", "/api/admin/payments", None),
    ("GET", f"/api/admin/payments/{TXN}/proof", None),
    ("POST", f"/api/admin/payments/{TXN}/confirm", None),
    ("POST", f"/api/admin/payments/{TXN}/reject", {"reason": "Wrong amount"}),
]


@pytest.mark.parametrize("method,path,body", ADMIN_ROUTES)
def test_an_admin_route_refuses_a_student_with_403(api, method, path, body):
    response = api.call(method, path, STUDENT, json=body)
    assert response.status_code == 403, response.text
    assert api.db.calls == []   # nothing was read or changed for the student


@pytest.mark.parametrize("method,path,body", ADMIN_ROUTES)
def test_an_admin_route_refuses_a_stranger_with_403_and_no_sign_in_with_401(api, method, path, body):
    assert api.call(method, path, str(uuid.uuid4()), json=body).status_code == 403
    assert api.call(method, path, None, json=body).status_code == 401


def test_the_admin_check_itself_tells_a_student_they_are_not_an_admin(api):
    assert api.call("GET", "/api/admin/me", STUDENT).json() == {"is_admin": False}
    assert api.call("GET", "/api/admin/me", ADMIN).json() == {"is_admin": True}


# ----------------------------------------------------------------------------------------------------------------------------
# Overview: totals and counts, the Philippine day boundary (UTC+8, so 16:00 UTC is the next day).
# ----------------------------------------------------------------------------------------------------------------------------
def fixed_day(monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 12, 9, 0, tzinfo=tz)

    monkeypatch.setattr(payments, "datetime", FixedDatetime)


def test_overview_totals_and_the_philippine_day_boundary(api, monkeypatch):
    fixed_day(monkeypatch)
    api.db.tables["pymt_txn"] += [
        purchase_row("a", "2026-12-11T15:59:59+00:00", credits=5, review="confirmed", reviewed_by=ADMIN),   # PH 23:59 on the 11th
        purchase_row("b", "2026-12-11T16:00:00+00:00", credits=20, review="unreviewed"),                   # PH 00:00 on the 12th
        purchase_row("c", "2026-12-12T15:59:59+00:00", credits=1, status="failed", review="not_required"),  # PH 23:59 on the 12th
        purchase_row("d", "2026-12-12T16:00:00+00:00", credits=5, status="rejected", review="rejected",
                     reversed_=5, reviewed_by=ADMIN, reason="Blurry receipt"),                              # PH 00:00 on the 13th
    ]
    overview = api.call("GET", "/api/admin/overview", ADMIN).json()
    assert overview["philippine_date"] == "2026-12-12"
    assert overview["all_time"] == {"count": 4, "credits": 31, "amount": 775.0}   # 25 pesos a credit in these rows
    assert overview["today"] == {"count": 2, "credits": 21, "amount": 525.0}      # b and c, not a or d
    assert overview["by_status"] == {"pending": 0, "approved": 2, "rejected": 1, "failed": 1}
    assert overview["by_review_state"] == {"unreviewed": 1, "confirmed": 1, "rejected": 1, "not_required": 1}
    assert overview["unreviewed_count"] == 1


# ----------------------------------------------------------------------------------------------------------------------------
# Payments list: filters, date range by Philippine day, paging, names and audit trail.
# ----------------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def listed(api, monkeypatch):
    fixed_day(monkeypatch)
    api.db.tables["pymt_txn"] += [
        purchase_row("a", "2026-12-11T15:59:59+00:00", credits=5, review="confirmed", reviewed_by=ADMIN),
        purchase_row("b", "2026-12-11T16:00:00+00:00", credits=20, review="unreviewed", reference="GC-1"),
        purchase_row("c", "2026-12-12T15:59:59+00:00", credits=1, status="failed", review="not_required"),
        purchase_row("d", "2026-12-12T16:00:00+00:00", credits=5, status="rejected", review="rejected",
                     reversed_=5, reviewed_by=ADMIN, reason="Blurry receipt"),
    ]
    api.db.tables["payment_audit"] += [
        {"pymt_txn_id": "d", "admin_id": ADMIN, "payment_audit_action": "submitted", "payment_audit_reason": None,
         "payment_audit_credits_reversed": 0, "payment_audit_created_at": "2026-12-12T16:00:00+00:00", "payment_audit_id": 1},
        {"pymt_txn_id": "d", "admin_id": ADMIN, "payment_audit_action": "rejected", "payment_audit_reason": "Blurry receipt",
         "payment_audit_credits_reversed": 5, "payment_audit_created_at": "2026-12-12T16:01:00+00:00", "payment_audit_id": 2},
    ]
    return api


def ids(response):
    return [item["pymt_txn_id"] for item in response.json()["items"]]


def test_the_payments_list_filters_by_status_and_review_state(listed):
    everything = listed.call("GET", "/api/admin/payments", ADMIN).json()
    assert everything["total"] == 4 and ids(listed.call("GET", "/api/admin/payments", ADMIN)) == ["a", "b", "c", "d"]
    assert everything["pending_count"] == 1
    assert ids(listed.call("GET", "/api/admin/payments?status=approved", ADMIN)) == ["a", "b"]
    assert ids(listed.call("GET", "/api/admin/payments?status=failed", ADMIN)) == ["c"]
    assert ids(listed.call("GET", "/api/admin/payments?status=rejected", ADMIN)) == ["d"]
    assert ids(listed.call("GET", "/api/admin/payments?status=pending", ADMIN)) == []
    assert ids(listed.call("GET", "/api/admin/payments?review_state=unreviewed", ADMIN)) == ["b"]


def test_the_payments_list_filters_by_philippine_date_inclusive(listed):
    today = listed.call("GET", "/api/admin/payments?from=2026-12-12&to=2026-12-12", ADMIN).json()
    assert sorted(item["pymt_txn_id"] for item in today["items"]) == ["b", "c"] and today["total"] == 2
    assert ids(listed.call("GET", "/api/admin/payments?from=2026-12-13", ADMIN)) == ["d"]
    assert ids(listed.call("GET", "/api/admin/payments?to=2026-12-11", ADMIN)) == ["a"]   # b starts the 12th in Manila
    assert listed.call("GET", "/api/admin/payments?from=2026-12-13&to=2026-12-12", ADMIN).status_code == 422


def test_the_payments_list_pages(listed):
    page = listed.call("GET", "/api/admin/payments?limit=2&offset=1", ADMIN).json()
    assert page["total"] == 4 and page["limit"] == 2 and page["offset"] == 1
    assert [item["pymt_txn_id"] for item in page["items"]] == ["b", "c"]
    assert listed.call("GET", "/api/admin/payments?limit=0", ADMIN).status_code == 422
    assert listed.call("GET", "/api/admin/payments?limit=201", ADMIN).status_code == 422
    assert listed.call("GET", "/api/admin/payments?status=paid", ADMIN).status_code == 422


def test_each_item_shows_who_sent_it_who_reviewed_it_and_why(listed):
    item = next(i for i in listed.call("GET", "/api/admin/payments", ADMIN).json()["items"] if i["pymt_txn_id"] == "d")
    assert item["user_name"] == "Ben Student" and item["user_email"] == "student@x.test"
    assert item["reviewed_by"] == "Ana Admin" and item["reject_reason"] == "Blurry receipt"
    assert item["review_state"] == "rejected" and item["credits_taken_back"] == 5 and item["status"] == "rejected"
    assert [step["action"] for step in item["audit"]] == ["submitted", "rejected"]
    assert item["audit"][1]["credits_taken_back"] == 5 and "pymt_txn_proof_file_path" not in item


# ----------------------------------------------------------------------------------------------------------------------------
# Submit: the credits are added in the same database call; a failure keeps a failed purchase and adds nothing.
# ----------------------------------------------------------------------------------------------------------------------------
def gcash_proof(reference="GC 12-345"):
    return {"reference_number": reference, "content_type": "image/png", "proof_data": PNG, "file_name": "r.png"}


def test_a_purchase_adds_its_credits_in_one_call_with_the_purchase_key(api):
    api.db.answers["submit_instant_purchase"] = lambda p: {"status": "paid", "credited": True, "balance": 5}
    result = asyncio.run(payment_service.submit(STUDENT, 5, "gcash", gcash_proof()))
    assert result["status"] == "approved" and result["balance"] == 5 and result["review_state"] == "unreviewed"
    assert result["amount"] == 125.0 and len(api.db.files) == 1
    name, params = api.db.calls[-1]
    assert name == "submit_instant_purchase" and params["p_credits"] == 5 and params["p_amount"] == 125.0
    assert params["p_reference"] == "GC 12-345" and params["p_proof_method"] == "gcash" and params["p_user_id"] == STUDENT
    assert params["p_file_path"].startswith(f"{STUDENT}/{result['pymt_txn_id']}/")


def test_a_purchase_whose_credits_cannot_be_added_is_kept_as_failed_and_refused(api):
    api.db.answers["submit_instant_purchase"] = {"status": "failed", "credited": False, "error": "ERROR: INVALID_AMOUNT"}
    response = api.call("POST", "/api/credits/purchase", STUDENT, json={"credit_amount": 5, "method": "gcash", "proof": {
        "reference_number": "GC-999", "content_type": "image/png", "proof_data": PNG}})
    assert response.status_code == 503 and "no credits were added" in response.json()["detail"]
    assert len(api.db.files) == 1   # the purchase row is kept, so its proof is kept with it


def test_a_reused_reference_number_is_refused_with_409_and_its_file_removed(api):
    api.db.answers["submit_instant_purchase"] = Exception(
        'duplicate key value violates unique constraint "pymt_txn_reference_once"')
    response = api.call("POST", "/api/credits/purchase", STUDENT, json={"credit_amount": 5, "method": "gcash", "proof": {
        "reference_number": " gc-12345 ", "content_type": "image/png", "proof_data": PNG}})
    assert response.status_code == 409 and "already used" in response.json()["detail"]
    assert api.db.files == {}


@pytest.mark.parametrize("typed", ["GC-12345", "gc 12345", " GC--12345 ", "gc1234-5"])
def test_reference_numbers_are_compared_without_spacing_case_or_dashes(typed):
    assert payments.reference_key(typed) == "GC12345"


def test_a_reference_with_too_few_characters_is_refused_before_anything_is_saved(api):
    with pytest.raises(PaymentError) as error:
        asyncio.run(payment_service.submit(STUDENT, 5, "gcash", gcash_proof("--  --")))
    assert error.value.status == 422 and api.db.calls == [] and api.db.files == {}


CARD_MESSAGE = "Card payments are not available. Pay by GCash or bank transfer and attach the receipt."


def test_card_is_refused_at_the_api_and_nothing_is_recorded(api):
    api.db.answers["submit_instant_purchase"] = {"status": "paid", "credited": True, "balance": 5}
    response = api.call("POST", "/api/credits/purchase", STUDENT, json={"credit_amount": 5, "method": "card"})
    assert response.status_code == 422 and response.json()["detail"] == CARD_MESSAGE
    assert [name for name, _ in api.db.calls] == [] and api.db.files == {}
    with pytest.raises(PaymentError) as error:
        asyncio.run(payment_service.submit(STUDENT, 5, "card"))
    assert error.value.status == 422 and str(error.value) == CARD_MESSAGE and api.db.calls == []


def test_a_purchase_with_no_method_is_refused_not_treated_as_card(api):
    response = api.call("POST", "/api/credits/purchase", STUDENT, json={"credit_amount": 5})
    assert response.status_code == 422 and api.db.calls == []
    unknown = api.call("POST", "/api/credits/purchase", STUDENT, json={"credit_amount": 5, "method": "paypal"})
    assert unknown.status_code == 422 and api.db.calls == []


def test_gcash_or_bank_transfer_without_a_receipt_is_refused(api):
    for method in ("gcash", "bank_transfer"):
        response = api.call("POST", "/api/credits/purchase", STUDENT, json={"credit_amount": 5, "method": method})
        assert response.status_code == 422 and api.db.calls == [], method


def test_the_migration_carries_the_database_guard_against_card_and_missing_receipts():
    guard = ("IF p_provider IS DISTINCT FROM 'gcash' AND p_provider IS DISTINCT FROM 'bank_transfer' THEN\n"
             "        RAISE EXCEPTION 'PAYMENT_METHOD_NOT_ALLOWED'")
    receipt = "IF coalesce(btrim(p_reference), '') = '' OR coalesce(btrim(p_file_path), '') = '' THEN"
    for name in ("020_instant_credits.sql", "migration.sql", "migration_full_019_020.sql"):
        text = (MIGRATIONS / name).read_text(encoding="utf-8")
        assert guard in text and receipt in text and "RAISE EXCEPTION 'PROOF_REQUIRED'" in text, name
        body = text[text.index("CREATE OR REPLACE FUNCTION public.submit_instant_purchase"):]
        assert body.index("PAYMENT_METHOD_NOT_ALLOWED") < body.index("INSERT INTO public.pymt_txn"), name


# ----------------------------------------------------------------------------------------------------------------------------
# Review: confirm adds nothing; reject passes on what the database took back and refuses a missing or long reason.
# ----------------------------------------------------------------------------------------------------------------------------
def test_confirm_reports_no_credits_added(api):
    api.db.answers["confirm_payment"] = {"status": "paid", "changed": True, "credited": False, "balance": 5}
    response = api.call("POST", f"/api/admin/payments/{TXN}/confirm", ADMIN)
    assert response.status_code == 200 and response.json() == {"status": "approved", "changed": True, "credited": False,
                                                               "balance": 5}


@pytest.mark.parametrize("reason,status", [("", 422), ("ab", 422), ("x" * 501, 422)])
def test_a_reject_reason_must_be_three_to_500_characters(api, reason, status):
    response = api.call("POST", f"/api/admin/payments/{TXN}/reject", ADMIN, json={"reason": reason})
    assert response.status_code == status and api.db.calls == []


def test_a_reject_reason_of_500_characters_is_accepted(api):
    api.db.answers["reject_payment"] = {"status": "rejected", "changed": True, "credited": False, "credits_taken_back": 15,
                                        "balance": 0}
    assert api.call("POST", f"/api/admin/payments/{TXN}/reject", ADMIN, json={"reason": "x" * 500}).status_code == 200


def test_a_reject_reports_the_credits_taken_back_and_a_second_reject_changes_nothing(api):
    api.db.answers["reject_payment"] = {"status": "rejected", "changed": True, "credited": False, "credits_taken_back": 15,
                                        "balance": 0}
    first = api.call("POST", f"/api/admin/payments/{TXN}/reject", ADMIN, json={"reason": "Wrong amount sent"}).json()
    assert first == {"status": "rejected", "changed": True, "credited": False, "credits_taken_back": 15, "balance": 0}
    api.db.answers["reject_payment"] = {"status": "rejected", "changed": False, "credited": False, "credits_taken_back": 15,
                                        "balance": 0}
    second = api.call("POST", f"/api/admin/payments/{TXN}/reject", ADMIN, json={"reason": "Wrong amount sent"}).json()
    assert second["changed"] is False and second["credits_taken_back"] == 15


@pytest.mark.parametrize("error,status", [("NOT_ADMIN", 403), ("OWN_PAYMENT", 403), ("PAYMENT_NOT_FOUND", 404),
                                          ("ALREADY_DECIDED", 409), ("NOT_REVIEWABLE", 409)])
def test_review_errors_from_the_database_become_clear_answers(api, error, status):
    api.db.answers["confirm_payment"] = Exception(f"P0001: {error}")
    assert api.call("POST", f"/api/admin/payments/{TXN}/confirm", ADMIN).status_code == status


def test_the_retired_approve_route_is_gone(api):
    assert api.call("POST", f"/api/admin/payments/{TXN}/approve", ADMIN).status_code == 404


# ----------------------------------------------------------------------------------------------------------------------------
# The migration files stay in step with each other.
# ----------------------------------------------------------------------------------------------------------------------------
MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def test_the_migration_copies_match_and_contain_no_placeholders():
    source = (MIGRATIONS / "020_instant_credits.sql").read_text(encoding="utf-8")
    assert (MIGRATIONS / "migration.sql").read_text(encoding="utf-8") == source
    combined = (MIGRATIONS / "migration_full_019_020.sql").read_text(encoding="utf-8")
    assert combined.endswith(source)
    assert combined.startswith((MIGRATIONS / "019_payment_verification.sql").read_text(encoding="utf-8"))
    for name in ("020_instant_credits.sql", "migration_undo.sql"):
        text = (MIGRATIONS / name).read_text(encoding="utf-8")
        assert not re.search(r"\bTODO\b|\bFIXME\b|\bXXX\b", text), name
