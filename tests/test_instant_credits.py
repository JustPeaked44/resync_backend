"""Purchases and the administrator's monitoring view, with a fake database client.

These check the routes, the monitoring totals and filters, and the Philippine-day rules. The SQL itself is checked on a real
PostgreSQL by test_payment_review_db.py and test_simulated_gateway.py, which need pgserver and are skipped without it."""
import re
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import Header
from fastapi.testclient import TestClient

import main
from services import payments

ADMIN = "00000000-0000-4000-8000-0000000000a1"
STUDENT = "00000000-0000-4000-8000-0000000000b2"
TXN = "11111111-1111-4111-8111-111111111111"
MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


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
    def __init__(self):
        self.tables = {"pymt_txn": [], "user": [], "payment_audit": [], "admin_user": []}
        self.calls, self.answers = [], {}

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


def purchase_row(txn, created, status="paid", credits=5, review="confirmed", reversed_=0, user=STUDENT, reference=None,
                 reviewed_by=None, reason=None):
    """A receipt purchase, as migrations 019 and 020 left it."""
    return {"pymt_txn_id": txn, "user_id": user, "pymt_txn_status": status, "pymt_txn_credits": credits,
            "pymt_txn_amount": credits * 25.0, "pymt_txn_provider": "gcash" if reference else "card",
            "pymt_txn_created_at": created, "pymt_txn_review_state": review, "pymt_txn_credits_reversed": reversed_,
            "pymt_txn_proof_reference": reference, "pymt_txn_proof_payer_name": None, "pymt_txn_proof_file_path": None,
            "pymt_txn_reviewed_at": created if reviewed_by else None, "pymt_txn_reviewed_by": reviewed_by,
            "pymt_txn_reject_reason": reason}


def gateway_row(txn, created, gateway_status, credits=5, method=None, session=None, paid_at=None):
    """A simulated-gateway checkout, as migration 021 records it."""
    paid = gateway_status == "paid"
    return {"pymt_txn_id": txn, "user_id": STUDENT, "pymt_txn_status": "paid" if paid else (
                "pending" if gateway_status == "pending" else "failed"),
            "pymt_txn_credits": credits, "pymt_txn_amount": credits * 25.0, "pymt_txn_provider": "simulated",
            "pymt_txn_created_at": created, "pymt_txn_review_state": "not_required", "pymt_txn_credits_reversed": 0,
            "pymt_txn_gateway_provider": "simulated", "pymt_txn_gateway_session_id": session or f"cs_sim_{txn}",
            "pymt_txn_gateway_status": gateway_status, "pymt_txn_gateway_method": method,
            "pymt_txn_gateway_paid_at": paid_at if paid else None}


@pytest.fixture
def api(monkeypatch):
    db = FakeDB()
    db.tables["admin_user"].append({"user_id": ADMIN})
    db.tables["user"] += [{"user_id": ADMIN, "user_first_name": "Ana", "user_last_name": "Admin", "user_email": "admin@x.test"},
                          {"user_id": STUDENT, "user_first_name": "Ben", "user_last_name": "Student", "user_email": "student@x.test"}]
    monkeypatch.setattr(payments.DatabasePersistenceService, "get_client", lambda: db)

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
# The read-only admin views refuse a student with 403; the decision routes are retired for everyone.
# ----------------------------------------------------------------------------------------------------------------------
READ_ROUTES = [
    ("GET", "/api/admin/overview"),
    ("GET", "/api/admin/payments"),
    ("GET", f"/api/admin/payments/{TXN}/proof"),
]


@pytest.mark.parametrize("method,path", READ_ROUTES)
def test_an_admin_read_route_refuses_a_student_with_403(api, method, path):
    assert api.call(method, path, STUDENT).status_code == 403
    assert api.db.calls == []   # nothing was read or changed for the student


@pytest.mark.parametrize("method,path", READ_ROUTES)
def test_an_admin_read_route_refuses_a_stranger_with_403_and_no_sign_in_with_401(api, method, path):
    assert api.call(method, path, str(uuid.uuid4())).status_code == 403
    assert api.call(method, path, None).status_code == 401


@pytest.mark.parametrize("user", [STUDENT, ADMIN, None])
@pytest.mark.parametrize("action", ["confirm", "reject"])
def test_confirm_and_reject_are_retired_for_everyone(api, user, action):
    response = api.call("POST", f"/api/admin/payments/{TXN}/{action}", user, json={"reason": "Wrong amount"})
    assert response.status_code == 410 and response.json() == {"detail": "The admin page is monitoring only."}
    assert api.db.calls == []


def test_the_admin_check_itself_tells_a_student_they_are_not_an_admin(api):
    assert api.call("GET", "/api/admin/me", STUDENT).json() == {"is_admin": False}
    assert api.call("GET", "/api/admin/me", ADMIN).json() == {"is_admin": True}


def test_the_receipt_purchase_route_is_retired_with_410(api):
    response = api.call("POST", "/api/credits/purchase", STUDENT, json={"credit_amount": 5, "method": "gcash"})
    assert response.status_code == 410 and response.json() == {"detail": "Purchases now go through checkout."}
    assert api.db.calls == [] and api.db.tables["pymt_txn"] == []


# ----------------------------------------------------------------------------------------------------------------------------
# Overview: totals, counts and the Philippine day boundary (UTC+8, so 16:00 UTC is the next day).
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
    assert overview["all_time"] == {"count": 2, "credits": 25, "amount": 625.0}   # only a and b added credits that were kept
    assert overview["today"] == {"count": 1, "credits": 20, "amount": 500.0}      # b; c failed, so it took nothing in
    assert overview["by_status"] == {"pending": 0, "approved": 2, "rejected": 1, "failed": 1}
    assert overview["by_review_state"] == {"unreviewed": 1, "confirmed": 1, "rejected": 1, "not_required": 1}
    assert overview["unreviewed_count"] == 1


def test_overview_counts_the_gateway_statuses(api, monkeypatch):
    fixed_day(monkeypatch)
    api.db.tables["pymt_txn"] += [
        gateway_row("g1", "2026-12-12T01:00:00+00:00", "paid", method="gcash", paid_at="2026-12-12T01:01:00+00:00"),
        gateway_row("g2", "2026-12-12T02:00:00+00:00", "pending"),
        gateway_row("g3", "2026-12-12T03:00:00+00:00", "cancelled"),
        purchase_row("r1", "2026-12-12T04:00:00+00:00", credits=1, review="unreviewed", reference="GC-1"),
    ]
    overview = api.call("GET", "/api/admin/overview", ADMIN).json()
    assert overview["by_gateway_status"] == {"pending": 1, "paid": 1, "cancelled": 1, "expired": 0}
    assert overview["all_time"]["count"] == 2 and overview["unreviewed_count"] == 1   # g1 paid and r1; pending and cancelled took nothing in


# ----------------------------------------------------------------------------------------------------------------------------
# Payments list: filters (status, review state, gateway status), date range by Philippine day, paging, names and audit trail.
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
        gateway_row("g", "2026-12-12T03:00:00+00:00", "paid", method="maya", session="cs_sim_" + "c" * 32,
                    paid_at="2026-12-12T16:31:00+00:00"),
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


def test_the_payments_list_filters_by_status_review_state_and_gateway_status(listed):
    everything = listed.call("GET", "/api/admin/payments", ADMIN).json()
    assert everything["total"] == 5 and ids(listed.call("GET", "/api/admin/payments", ADMIN)) == ["a", "b", "c", "d", "g"]
    assert everything["pending_count"] == 1
    assert ids(listed.call("GET", "/api/admin/payments?status=approved", ADMIN)) == ["a", "b", "g"]
    assert ids(listed.call("GET", "/api/admin/payments?status=failed", ADMIN)) == ["c"]
    assert ids(listed.call("GET", "/api/admin/payments?status=rejected", ADMIN)) == ["d"]
    assert ids(listed.call("GET", "/api/admin/payments?review_state=unreviewed", ADMIN)) == ["b"]
    assert ids(listed.call("GET", "/api/admin/payments?gateway_status=paid", ADMIN)) == ["g"]
    assert ids(listed.call("GET", "/api/admin/payments?gateway_status=expired", ADMIN)) == []
    assert listed.call("GET", "/api/admin/payments?gateway_status=refunded", ADMIN).status_code == 422


def test_each_item_says_where_it_came_from_and_its_gateway_fields(listed):
    items = {i["pymt_txn_id"]: i for i in listed.call("GET", "/api/admin/payments", ADMIN).json()["items"]}
    assert items["g"]["provider"] == "simulated" and items["g"]["gateway_status"] == "paid"
    assert items["g"]["method"] == "maya" and items["g"]["session_id"] == "cs_sim_" + "c" * 32
    assert items["g"]["paid_at"] == "2026-12-12T16:31:00+00:00"
    assert items["b"]["provider"] == "receipt" and items["b"]["gateway_status"] is None and items["b"]["method"] == "gcash"


def test_the_payments_list_filters_by_philippine_date_inclusive(listed):
    today = listed.call("GET", "/api/admin/payments?from=2026-12-12&to=2026-12-12", ADMIN).json()
    assert sorted(item["pymt_txn_id"] for item in today["items"]) == ["b", "c", "g"] and today["total"] == 3
    assert ids(listed.call("GET", "/api/admin/payments?from=2026-12-13", ADMIN)) == ["d"]
    assert ids(listed.call("GET", "/api/admin/payments?to=2026-12-11", ADMIN)) == ["a"]   # b starts the 12th in Manila
    assert listed.call("GET", "/api/admin/payments?from=2026-12-13&to=2026-12-12", ADMIN).status_code == 422


def test_the_payments_list_pages(listed):
    page = listed.call("GET", "/api/admin/payments?limit=2&offset=1", ADMIN).json()
    assert page["total"] == 5 and page["limit"] == 2 and page["offset"] == 1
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
# The migration files stay in step with each other.
# ----------------------------------------------------------------------------------------------------------------------------
def test_the_migration_copy_is_migration_021_and_contains_no_placeholders():
    source = (MIGRATIONS / "021_simulated_gateway.sql").read_text(encoding="utf-8")
    assert (MIGRATIONS / "migration.sql").read_text(encoding="utf-8") == source
    for name in ("021_simulated_gateway.sql", "021_simulated_gateway_undo.sql"):
        text = (MIGRATIONS / name).read_text(encoding="utf-8")
        assert not re.search(r"\bTODO\b|\bFIXME\b|\bXXX\b", text), name


def test_the_combined_019_020_file_still_ends_with_020():
    source = (MIGRATIONS / "020_instant_credits.sql").read_text(encoding="utf-8")
    combined = (MIGRATIONS / "migration_full_019_020.sql").read_text(encoding="utf-8")
    assert combined.endswith(source)
    assert combined.startswith((MIGRATIONS / "019_payment_verification.sql").read_text(encoding="utf-8"))


def test_the_retired_approve_route_is_gone(api):
    assert api.call("POST", f"/api/admin/payments/{TXN}/approve", ADMIN).status_code == 404
