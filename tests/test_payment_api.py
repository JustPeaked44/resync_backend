"""The payment routes end to end: the real FastAPI app, the real SQL of migration 019 on a local PostgreSQL, and a small stand-in for
the Supabase client that connects as the server role (so the database's permissions apply). Skipped without pgserver."""
import base64
import datetime as dt
import decimal
import uuid

import pytest

pytest.importorskip("pgserver")
psycopg = pytest.importorskip("psycopg")

from fastapi import Header
from fastapi.testclient import TestClient
from psycopg import sql

import main
from services import credits, payments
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


def test_pending_then_approved_adds_credits_once_and_shows_everywhere(app):
    response = buy(app)
    assert response.status_code == 200, response.text
    txn = response.json()["pymt_txn_id"]
    assert response.json()["status"] == "pending" and response.json()["amount"] == 125 and balance(app) == 0
    assert app.call("GET", "/api/credits/payments", app.db.student).json()["items"][0]["status"] == "pending"
    queue = app.call("GET", "/api/admin/payments", app.db.admin).json()
    assert queue["pending_count"] == 1 and queue["items"][0]["user_email"] == f"{app.db.student}@x.test"
    assert queue["items"][0]["reference_number"] == "REF-1001" and "pymt_txn_proof_file_path" not in queue["items"][0]
    proof = app.call("GET", f"/api/admin/payments/{txn}/proof", app.db.admin)
    assert proof.status_code == 200 and proof.content.startswith(b"\x89PNG") and proof.headers["x-content-type-options"] == "nosniff"

    first = app.call("POST", f"/api/admin/payments/{txn}/approve", app.db.admin).json()
    again = app.call("POST", f"/api/admin/payments/{txn}/approve", app.db.admin).json()
    assert first == {"status": "approved", "credited": True, "balance": 5} and again["credited"] is False
    assert balance(app) == 5
    history = app.call("GET", "/api/credits/history", app.db.student).json()["entries"]
    assert [(e["kind"], e["delta"], e["balance_after"]) for e in history] == [("purchase", 5, 5)]
    approved = app.call("GET", "/api/admin/payments?status=approved", app.db.admin).json()["items"][0]
    assert [step["action"] for step in approved["audit"]] == ["submitted", "approved"]
    assert app.call("GET", "/api/credits/payments", app.db.student).json()["items"][0]["status"] == "approved"


def test_rejected_adds_nothing_and_tells_the_person_why(app):
    txn = buy(app).json()["pymt_txn_id"]
    assert app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={}).status_code == 422
    assert app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={"reason": "    "}).status_code == 422
    result = app.call("POST", f"/api/admin/payments/{txn}/reject", app.db.admin, json={"reason": "Wrong amount sent"})
    assert result.json()["status"] == "rejected" and balance(app) == 0
    mine = app.call("GET", "/api/credits/payments", app.db.student).json()["items"][0]
    assert mine["status"] == "rejected" and mine["reject_reason"] == "Wrong amount sent"
    assert app.call("POST", f"/api/admin/payments/{txn}/approve", app.db.admin).status_code == 409
    assert balance(app) == 0
    assert buy(app).status_code == 200   # a rejected reference may be sent again


def test_a_student_or_a_stranger_cannot_use_admin_routes(app):
    txn = buy(app).json()["pymt_txn_id"]
    stranger = str(uuid.uuid4())
    assert app.call("GET", "/api/admin/me", app.db.student).json() == {"is_admin": False}
    assert app.call("GET", "/api/admin/me", app.db.admin).json() == {"is_admin": True}
    for user, expected in ((app.db.student, 403), (stranger, 403), (None, 401)):
        for method, path in (("GET", "/api/admin/payments"), ("GET", f"/api/admin/payments/{txn}/proof"),
                             ("POST", f"/api/admin/payments/{txn}/approve"), ("POST", f"/api/admin/payments/{txn}/reject")):
            response = app.call(method, path, user, json={"reason": "because"} if method == "POST" else None)
            assert response.status_code == expected, (user, path, response.text)
    # another person's proof is not readable through the user route either
    assert app.call("GET", f"/api/credits/payments/{txn}/proof", stranger).status_code == 404
    assert app.call("GET", f"/api/credits/payments/{txn}/proof", app.db.student).status_code == 200
    # the user id header must be the signed-in person
    forged = app.client.post("/api/credits/purchase", json={"credit_amount": 5},
                             headers={"Authorization": f"Bearer {stranger}", "X-User-Id": app.db.student})
    assert forged.status_code == 403 and balance(app) == 0


def test_an_admin_cannot_verify_their_own_payment(app):
    txn = buy(app, user=app.db.admin).json()["pymt_txn_id"]
    assert app.call("POST", f"/api/admin/payments/{txn}/approve", app.db.admin).status_code == 403
    assert balance(app, app.db.admin) == 0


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


def test_duplicate_submissions_make_one_request(app):
    assert buy(app).status_code == 200
    duplicate = buy(app)
    assert duplicate.status_code == 409 and "already used" in duplicate.json()["detail"]
    assert len(app.supabase.files) == 1   # the refused upload was removed
    assert buy(app, method="card").status_code == 200
    assert buy(app, method="card").status_code == 409
    for number in range(3):
        assert buy(app, reference=f"REF-20{number}0").status_code == 200
    assert buy(app, reference="REF-9999").status_code == 429   # five payments already waiting
    assert balance(app) == 0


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
        assert app.call("POST", f"/api/admin/payments/{txn}/approve", app.db.admin).status_code == 404
        assert app.call("GET", f"/api/admin/payments/{txn}/proof", app.db.admin).status_code == 404
