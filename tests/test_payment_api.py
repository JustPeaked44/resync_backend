"""The payment routes end to end: the real FastAPI app, the real SQL of migrations 019 and 020 on a local PostgreSQL, and a small
stand-in for the Supabase client that connects as the server role (so the database's permissions apply). Skipped without pgserver."""
import base64
import datetime as dt
import decimal
import uuid
from datetime import timedelta, timezone

import pytest

pytest.importorskip("pgserver")
psycopg = pytest.importorskip("psycopg")

from fastapi import Header
from fastapi.testclient import TestClient
from psycopg import sql

import main
from services import credits, payments
import test_payment_review_db as review
from test_payment_review_db import db, server  # noqa: F401  (fixtures)

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"receipt" * 8).decode()
PDF = base64.b64encode(b"%PDF-1.4 receipt").decode()


def plain(value):
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, dt.datetime):
        return value.isoformat()
    return value


class Query:
    def __init__(self, uri, table):
        self.uri, self.table, self.columns, self.where, self.args = uri, table, "*", [], []
        self.order_by, self.row, self.max = None, None, None

    def select(self, columns):
        self.columns = columns
        return self

    def eq(self, column, value):
        self.where.append(sql.SQL("{} = %s").format(sql.Identifier(column)))
        self.args.append(value)
        return self

    def in_(self, column, values):
        self.where.append(sql.SQL("{}::text = ANY(%s)").format(sql.Identifier(column)))
        self.args.append([str(v) for v in values])
        return self

    def order(self, column, desc=False):
        self.order_by = (column, desc)
        return self

    def limit(self, count):
        self.max = count
        return self

    def insert(self, row):
        self.row = row
        return self

    def execute(self):
        table = sql.Identifier("public", self.table)
        if self.row is not None:
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                table, sql.SQL(", ").join(map(sql.Identifier, self.row)), sql.SQL(", ").join(sql.Placeholder() * len(self.row)))
            args = list(self.row.values())
        else:
            names = [sql.Identifier(c.strip()) for c in self.columns.split(",")]
            query = sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(names), table)
            if self.where:
                query += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(self.where)
            if self.order_by:
                query += sql.SQL(" ORDER BY {} {}").format(sql.Identifier(self.order_by[0]), sql.SQL("DESC" if self.order_by[1] else "ASC"))
            if self.max:
                query += sql.SQL(" LIMIT {}").format(sql.Literal(self.max))
            args = self.args
        with psycopg.connect(self.uri, autocommit=True) as conn:
            conn.execute("SET ROLE service_role")
            cursor = conn.execute(query, args)
            data = [] if self.row is not None else [
                {column.name: plain(value) for column, value in zip(cursor.description, row)} for row in cursor.fetchall()]
        return type("Result", (), {"data": data})()


class FakeSupabase:
    def __init__(self, uri):
        self.uri, self.files, self.storage, self.fail_upload = uri, {}, self, False

    def table(self, name):
        return Query(self.uri, name)

    def rpc(self, name, params):
        def execute():
            query = sql.SQL("SELECT public.{}({})").format(sql.Identifier(name), sql.SQL(", ").join(
                sql.SQL("{} => %s").format(sql.Identifier(key)) for key in params))
            with psycopg.connect(self.uri, autocommit=True) as conn:
                conn.execute("SET ROLE service_role")
                return type("Result", (), {"data": conn.execute(query, list(params.values())).fetchone()[0]})()
        return type("Call", (), {"execute": staticmethod(execute)})()

    # storage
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


@pytest.fixture
def app(db, monkeypatch):  # noqa: F811
    supabase = FakeSupabase(db.uri)
    monkeypatch.setattr(payments.DatabasePersistenceService, "get_client", lambda: supabase)
    monkeypatch.setattr(credits.DatabasePersistenceService, "get_client", lambda: supabase)
    monkeypatch.setenv("SIMULATED_PAYMENTS_ENABLED", "true")

    async def signed_in(authorization: str = Header(None)):
        if not authorization:
            raise main.HTTPException(status_code=401, detail="Sign in.")
        return authorization.removeprefix("Bearer ")

    main.app.dependency_overrides[main.get_authenticated_user_id] = signed_in
    box = type("App", (), {})()
    box.client, box.db, box.supabase = TestClient(main.app), db, supabase

    def call(method, path, user, **kwargs):
        headers = {"Authorization": f"Bearer {user}", "X-User-Id": user} if user else {}
        return box.client.request(method, path, headers=headers, **kwargs)

    box.call = call
    yield box
    main.app.dependency_overrides.clear()


def buy(app, method="gcash", credits_wanted=5, reference="REF-1001", user=None, content_type="image/png", data=PNG):
    body = {"credit_amount": credits_wanted, "method": method}
    if method != "card":
        body["proof"] = {"reference_number": reference, "content_type": content_type, "proof_data": data, "file_name": "r.png"}
    return app.call("POST", "/api/credits/purchase", user or app.db.student, json=body)


def balance(app, user=None):
    user = user or app.db.student
    return app.call("GET", "/api/credits/balance", user).json()["balance"]


def test_a_purchase_adds_its_credits_at_once_and_the_administrator_confirms_afterwards(app):
    response = buy(app)
    assert response.status_code == 200, response.text
    txn = response.json()["pymt_txn_id"]
    assert response.json()["status"] == "approved" and response.json()["review_state"] == "unreviewed"
    assert response.json()["amount"] == 125 and response.json()["balance"] == 5 and balance(app) == 5
    mine = app.call("GET", "/api/credits/payments", app.db.student).json()["items"][0]
    assert mine["status"] == "approved" and mine["review_state"] == "unreviewed"
    overview = app.call("GET", "/api/admin/overview", app.db.admin).json()
    assert overview["unreviewed_count"] == 1 and overview["all_time"]["count"] == 1
    proof = app.call("GET", f"/api/admin/payments/{txn}/proof", app.db.admin)
    assert proof.status_code == 200 and proof.content.startswith(b"\x89PNG") and proof.headers["x-content-type-options"] == "nosniff"

    confirmed = app.call("POST", f"/api/admin/payments/{txn}/confirm", app.db.admin).json()
    again = app.call("POST", f"/api/admin/payments/{txn}/confirm", app.db.admin).json()
    assert confirmed == {"status": "approved", "changed": True, "credited": False, "balance": 5}
    assert again["changed"] is False and balance(app) == 5
    item = app.call("GET", "/api/admin/payments?status=approved", app.db.admin).json()["items"][0]
    assert [step["action"] for step in item["audit"]] == ["submitted", "confirmed"]
    assert item["user_email"] == f"{app.db.student}@x.test" and item["reference_number"] == "REF-1001"
    assert "pymt_txn_proof_file_path" not in item


def test_a_rejection_takes_back_the_unused_credits_and_says_why(app):
    txn = buy(app, credits_wanted=20, reference="REF-2020").json()["pymt_txn_id"]
    assert balance(app) == 20
    review.debit(app.db, 5)   # five credits used on scans
    assert balance(app) == 15
    assert app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={}).status_code == 422
    assert app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={"reason": "    "}).status_code == 422
    result = app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={"reason": "Wrong amount sent"}).json()
    assert result == {"status": "rejected", "changed": True, "credited": False, "credits_taken_back": 15, "balance": 0}
    assert balance(app) == 0
    mine = app.call("GET", "/api/credits/payments", app.db.student).json()["items"][0]
    assert mine["status"] == "rejected" and mine["reject_reason"] == "Wrong amount sent" and mine["credits_taken_back"] == 15
    assert app.call("POST", f"/api/admin/payments/{txn}/confirm", app.db.admin).status_code == 409
    assert app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={"reason": "again"}).json()["changed"] is False
    assert balance(app) == 0
    assert buy(app, reference="REF-2020").status_code == 409   # a rejected reference number stays used


def test_a_student_or_a_stranger_cannot_use_admin_routes(app):
    txn = buy(app).json()["pymt_txn_id"]
    stranger = str(uuid.uuid4())
    assert app.call("GET", "/api/admin/me", app.db.student).json() == {"is_admin": False}
    assert app.call("GET", "/api/admin/me", app.db.admin).json() == {"is_admin": True}
    for user, expected in ((app.db.student, 403), (stranger, 403), (None, 401)):
        for method, path in (("GET", "/api/admin/overview"), ("GET", "/api/admin/payments"),
                             ("GET", f"/api/admin/payments/{txn}/proof"),
                             ("POST", f"/api/admin/payments/{txn}/confirm"), ("POST", f"/api/admin/payments/{txn}/reject")):
            response = app.call(method, path, user, json={"reason": "because"} if method == "POST" else None)
            assert response.status_code == expected, (user, path, response.text)
    assert app.call("GET", f"/api/credits/payments/{txn}/proof", stranger).status_code == 404
    assert app.call("GET", f"/api/credits/payments/{txn}/proof", app.db.student).status_code == 200
    forged = app.client.post("/api/credits/purchase", json={"credit_amount": 5, "method": "gcash"},
                             headers={"Authorization": f"Bearer {stranger}", "X-User-Id": app.db.student})
    assert forged.status_code == 403 and balance(app) == 0


def test_an_admin_cannot_review_their_own_purchase(app):
    txn = buy(app, user=app.db.admin).json()["pymt_txn_id"]
    assert app.call("POST", f"/api/admin/payments/{txn}/confirm", app.db.admin).status_code == 403
    assert app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={"reason": "my own"}).status_code == 403
    assert balance(app, app.db.admin) == 5


def test_bad_proofs_are_refused_and_record_nothing(app):
    cases = [
        ({"method": "gcash", "content_type": "application/zip"}, 422),
        ({"data": base64.b64encode(b"MZ this is a program").decode()}, 422),        # not really a PNG
        ({"data": "not-base64!"}, 422),
        ({"data": "A" * (3 * 1024 * 1024)}, 413),
        ({"reference": "<script>"}, 422),
        ({"credits_wanted": 7}, 422),                                              # not a package
    ]
    for changes, expected in cases:
        response = buy(app, **changes)
        assert response.status_code == expected, (changes.keys(), response.text)
    missing = app.call("POST", "/api/credits/purchase", app.db.student, json={"credit_amount": 5, "method": "gcash"})
    assert missing.status_code == 422
    assert app.call("GET", "/api/credits/payments", app.db.student).json()["items"] == [] and app.supabase.files == {}
    assert buy(app, content_type="application/pdf", data=PDF).status_code == 200


def test_a_reference_number_is_refused_in_any_spacing_or_case(app):
    assert buy(app, reference="REF-1001").status_code == 200
    for reference in ("ref 1001", " REF1001 ", "ref--1001"):
        duplicate = buy(app, reference=reference)
        assert duplicate.status_code == 409 and "already used" in duplicate.json()["detail"], reference
    assert len(app.supabase.files) == 1   # the refused uploads were removed
    refused = buy(app, method="card")
    assert refused.status_code == 422 and "Card payments are not available" in refused.json()["detail"]
    assert balance(app) == 5   # the card attempt recorded nothing and added nothing


def test_card_and_a_purchase_without_a_method_are_refused(app):
    card = app.call("POST", "/api/credits/purchase", app.db.student, json={"credit_amount": 5, "method": "card"})
    assert card.status_code == 422 and card.json()["detail"].startswith("Card payments are not available")
    nothing = app.call("POST", "/api/credits/purchase", app.db.student, json={"credit_amount": 5})
    assert nothing.status_code == 422
    assert app.call("GET", "/api/credits/payments", app.db.student).json()["items"] == [] and balance(app) == 0


def test_a_failed_upload_records_no_payment(app):
    app.supabase.fail_upload = True
    response = buy(app)
    assert response.status_code == 503 and "Nothing was charged" in response.json()["detail"]
    assert app.call("GET", "/api/credits/payments", app.db.student).json()["items"] == []


def test_the_old_instant_credit_routes_are_gone(app):
    for path in ("/api/credits/checkout", "/api/credits/confirm", "/api/credits/proof"):
        assert app.call("POST", path, app.db.student, json={"credit_amount": 50, "pymt_txn_id": "x"}).status_code == 410
    assert balance(app) == 0


def test_unknown_or_malformed_payment_ids_are_not_found(app):
    for txn in ("nope", str(uuid.uuid4())):
        assert app.call("POST", f"/api/admin/payments/{txn}/confirm", app.db.admin).status_code == 404
        assert app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={"reason": "not here"}).status_code == 404
        assert app.call("GET", f"/api/admin/payments/{txn}/proof", app.db.admin).status_code == 404


def test_the_overview_and_the_filters_count_today_in_the_philippines(app):
    buy(app, reference="REF-3001")
    buy(app, reference="REF-3002")
    today = dt.datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    overview = app.call("GET", "/api/admin/overview", app.db.admin).json()
    assert overview["philippine_date"] == today
    assert overview["all_time"] == {"count": 2, "credits": 10, "amount": 250.0}
    assert overview["today"]["count"] == 2 and overview["by_review_state"]["unreviewed"] == 2
    listed = app.call("GET", f"/api/admin/payments?review_state=unreviewed&from={today}&to={today}&limit=1", app.db.admin).json()
    assert listed["total"] == 2 and len(listed["items"]) == 1 and listed["pending_count"] == 2
    assert app.call("GET", f"/api/admin/payments?from={today}&to=2000-01-01", app.db.admin).status_code == 422
