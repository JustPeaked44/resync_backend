"""The payment routes end to end on a local PostgreSQL: the real FastAPI app, the real SQL of migrations 019, 020 and 021, and a
small stand-in for the Supabase client that connects as the server role (so the database's permissions apply).

Skipped without pgserver. The gateway flows themselves are in test_simulated_gateway.py, which reuses the fixtures below."""
import datetime as dt
import decimal
import uuid
from datetime import timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("pgserver")
psycopg = pytest.importorskip("psycopg")

from fastapi import Header
from fastapi.testclient import TestClient
from psycopg import sql

import main
from services import credits, payments
from tests.test_payment_review_db import M019, M020, make_box, server  # noqa: F401  (fixtures)

M021 = (Path(__file__).resolve().parent.parent / "migrations" / "021_simulated_gateway.sql").read_text(encoding="utf-8")
ADMIN_ONLY_TEXT = "The admin page is monitoring only."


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

    def execute(self):
        table = sql.Identifier("public", self.table)
        names = [sql.Identifier(c.strip()) for c in self.columns.split(",")]
        query = sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(names), table)
        if self.where:
            query += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(self.where)
        if self.order_by:
            query += sql.SQL(" ORDER BY {} {}").format(sql.Identifier(self.order_by[0]), sql.SQL("DESC" if self.order_by[1] else "ASC"))
        if self.max:
            query += sql.SQL(" LIMIT {}").format(sql.Literal(self.max))
        with psycopg.connect(self.uri, autocommit=True) as conn:
            conn.execute("SET ROLE service_role")
            cursor = conn.execute(query, self.args)
            data = [{column.name: plain(value) for column, value in zip(cursor.description, row)} for row in cursor.fetchall()]
        return type("Result", (), {"data": data})()


class FakeSupabase:
    def __init__(self, uri):
        self.uri, self.files, self.storage = uri, {}, self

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

    def from_(self, bucket):
        return self

    def download(self, path):
        return self.files[path]


@pytest.fixture
def db(server):  # noqa: F811
    """Migrations 019, 020 and 021, each run twice, as a database owner might; then one student and one administrator."""
    return make_box(server, [M019, M020, M021, M021])


@pytest.fixture
def app(db, monkeypatch):  # noqa: F811
    supabase = FakeSupabase(db.uri)
    monkeypatch.setattr(payments.DatabasePersistenceService, "get_client", lambda: supabase)
    monkeypatch.setattr(credits.DatabasePersistenceService, "get_client", lambda: supabase)
    monkeypatch.setattr(credits, "CREDITS_ENABLED", True)
    monkeypatch.setenv("PAYMENT_PROVIDER", "simulated")
    monkeypatch.setenv("SIMULATED_GATEWAY_SECRET", "test-secret-for-the-simulated-gateway")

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


def balance(app, user=None):
    return app.call("GET", "/api/credits/balance", user or app.db.student, ).json().get("balance")


def test_the_receipt_purchase_is_retired_and_records_nothing(app):
    for body in ({"credit_amount": 5, "method": "gcash", "proof": {"reference_number": "GC-1", "content_type": "image/png",
                                                                    "proof_data": "AAAA"}}, {"credit_amount": 5, "method": "card"}):
        response = app.call("POST", "/api/credits/purchase", app.db.student, json=body)
        assert response.status_code == 410 and response.json() == {"detail": "Purchases now go through checkout."}
    assert app.call("GET", "/api/credits/payments", app.db.student).json()["items"] == []


def test_the_old_instant_credit_routes_are_gone(app):
    for path in ("/api/credits/checkout", "/api/credits/confirm", "/api/credits/proof"):
        assert app.call("POST", path, app.db.student, json={"credit_amount": 50, "pymt_txn_id": "x"}).status_code == 410
    assert balance(app) == 0


@pytest.mark.parametrize("user", ["student", "stranger", "admin"])
def test_the_admin_confirm_and_reject_answer_410_for_everyone(app, user):
    who = {"student": app.db.student, "stranger": str(uuid.uuid4()), "admin": app.db.admin}[user]
    txn = str(uuid.uuid4())
    confirm = app.call("POST", f"/api/admin/payments/{txn}/confirm", who)
    reject = app.call("POST", f"/api/admin/payments/{txn}/reject", who, json={"reason": "Wrong amount"})
    assert confirm.status_code == 410 and confirm.json() == {"detail": ADMIN_ONLY_TEXT}
    assert reject.status_code == 410 and reject.json() == {"detail": ADMIN_ONLY_TEXT}
    assert balance(app) == 0


def test_a_student_or_a_stranger_cannot_read_the_admin_views(app):
    stranger = str(uuid.uuid4())
    assert app.call("GET", "/api/admin/me", app.db.student).json() == {"is_admin": False}
    assert app.call("GET", "/api/admin/me", app.db.admin).json() == {"is_admin": True}
    for user, expected in ((app.db.student, 403), (stranger, 403), (None, 401)):
        for path in ("/api/admin/overview", "/api/admin/payments"):
            assert app.call("GET", path, user).status_code == expected, (user, path)


def test_the_admin_list_and_overview_show_gateway_fields(app):
    session = app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 5}).json()["session_id"]
    app.call("POST", f"/api/payments/{session}/pay", app.db.student, json={"method": "maya"})
    cancelled = app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 1}).json()["session_id"]
    app.call("POST", f"/api/payments/{cancelled}/cancel", app.db.student)
    pending = app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 20}).json()["session_id"]

    overview = app.call("GET", "/api/admin/overview", app.db.admin).json()
    assert overview["by_gateway_status"] == {"pending": 1, "paid": 1, "cancelled": 1, "expired": 0}

    listed = app.call("GET", "/api/admin/payments", app.db.admin).json()
    by_session = {item["session_id"]: item for item in listed["items"]}
    paid = by_session[session]
    assert paid["provider"] == "simulated" and paid["gateway_status"] == "paid" and paid["method"] == "maya"
    assert paid["paid_at"] and paid["status"] == "approved" and paid["amount"] == 125.0
    assert by_session[pending]["gateway_status"] == "pending"
    only_paid = app.call("GET", "/api/admin/payments?gateway_status=paid", app.db.admin).json()["items"]
    assert [item["session_id"] for item in only_paid] == [session]
    assert app.call("GET", "/api/admin/payments?gateway_status=refunded", app.db.admin).status_code == 422


def test_the_student_history_shows_gateway_status_method_and_paid_time(app):
    session = app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 1}).json()["session_id"]
    app.call("POST", f"/api/payments/{session}/pay", app.db.student, json={"method": "gcash"})
    item = app.call("GET", "/api/credits/payments", app.db.student).json()["items"][0]
    assert item["provider"] == "simulated" and item["gateway_status"] == "paid" and item["method"] == "gcash"
    assert item["session_id"] == session and item["paid_at"]


def test_unknown_or_malformed_payment_ids_are_not_found(app):
    for txn in ("nope", str(uuid.uuid4())):
        assert app.call("GET", f"/api/admin/payments/{txn}/proof", app.db.admin).status_code == 404
        assert app.call("GET", f"/api/credits/payments/{txn}/proof", app.db.student).status_code == 404


def test_the_overview_counts_today_in_the_philippines(app):
    app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 5})
    app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 20})
    today = dt.datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    overview = app.call("GET", "/api/admin/overview", app.db.admin).json()
    assert overview["philippine_date"] == today
    assert overview["all_time"]["count"] == 2 and overview["today"]["count"] == 2
    assert app.call("GET", f"/api/admin/payments?from={today}&to=2000-01-01", app.db.admin).status_code == 422


def test_the_admin_list_filters_by_method_source_and_search(app):
    session = app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 5}).json()["session_id"]
    app.call("POST", f"/api/payments/{session}/pay", app.db.student, json={"method": "maya"})

    def sessions(query):
        response = app.call("GET", f"/api/admin/payments?{query}", app.db.admin)
        assert response.status_code == 200
        return [item["session_id"] for item in response.json()["items"]]

    assert sessions("method=maya") == [session]
    assert sessions("method=card") == []
    assert sessions("source=checkout") == [session]
    assert sessions("source=receipt") == []
    assert sessions(f"q={session}") == [session]
    assert sessions("q=nobody-by-this-name") == []
    assert app.call("GET", "/api/admin/payments?method=cash", app.db.admin).status_code == 422
