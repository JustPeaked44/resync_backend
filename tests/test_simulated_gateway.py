"""The simulated payment gateway: checkout, test-mode pay, the signed webhook, cancel and expiry, and migration 021.

The signature tests need no database. The flow tests run the real SQL of migrations 019 to 021 on a local PostgreSQL and are
skipped without pgserver (they reuse the fixtures of test_payment_api.py)."""
import importlib.util
import json
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi import Header
from fastapi.testclient import TestClient

import main
from services import payment_gateway as gateway

ROOT = Path(__file__).resolve().parent.parent
M019 = (ROOT / "migrations" / "019_payment_verification.sql").read_text(encoding="utf-8")
M020 = (ROOT / "migrations" / "020_instant_credits.sql").read_text(encoding="utf-8")
M021 = (ROOT / "migrations" / "021_simulated_gateway.sql").read_text(encoding="utf-8")
NEEDS_DB = "needs pgserver and psycopg (pip install pgserver \"psycopg[binary]\")"
DB_AVAILABLE = all(importlib.util.find_spec(name) for name in ("pgserver", "psycopg"))

if DB_AVAILABLE:
    import psycopg
    from tests.test_payment_api import app, db  # noqa: F401  (fixtures on a local PostgreSQL)
    from tests.test_payment_review_db import server  # noqa: F401
else:
    # Without pgserver the database tests skip; the signature and configuration tests below still run.
    @pytest.fixture
    def app():
        pytest.skip(NEEDS_DB)

    @pytest.fixture
    def db():
        pytest.skip(NEEDS_DB)

    @pytest.fixture
    def server():
        pytest.skip(NEEDS_DB)
SECRET = "test-secret-for-the-simulated-gateway"
UNAVAILABLE = "Test payments are not set up on this server."
EXPIRED = "This checkout has expired. Start a new purchase."
CANCELLED = "This checkout was cancelled. Start a new purchase."
ALREADY_PAID = "This checkout is already paid, so it cannot be cancelled."


@pytest.fixture
def secret(monkeypatch):
    monkeypatch.setenv("PAYMENT_PROVIDER", "simulated")
    monkeypatch.setenv("SIMULATED_GATEWAY_SECRET", SECRET)
    return SECRET


def event(session, method="gcash", amount=12500, event_id=None):
    return {"id": event_id or f"evt_sim_{uuid.uuid4().hex}", "type": "checkout_session.payment.paid",
            "session_id": session, "method": method, "amount": amount}


def raw(payload):
    return json.dumps(payload, separators=(",", ":")).encode()


def post_webhook(client, body, header):
    return client.post("/api/payments/webhook", content=body, headers={gateway.SIGNATURE_HEADER: header})


# ----------------------------------------------------------------------------------------------------------------------------
# Signatures: no database, no network.
# ----------------------------------------------------------------------------------------------------------------------------
def test_the_header_is_named_like_the_contract():
    assert gateway.SIGNATURE_HEADER == "Simulated-Signature"


def test_a_valid_signature_is_accepted(secret):
    body = raw(event("cs_sim_x"))
    now = time.time()
    assert gateway.verify_event(gateway.sign_event(body, int(now)), body, now=now) is True


def test_the_header_has_the_paymongo_shape(secret):
    header = gateway.sign_event(b"{}", 1700000000)
    assert header.startswith("t=1700000000,te=") and len(header.split("te=")[1]) == 64


@pytest.mark.parametrize("case", ["tampered_body", "wrong_secret", "old_timestamp", "future_timestamp",
                                  "missing_header", "garbage_header", "missing_te"])
def test_a_bad_signature_is_refused(secret, monkeypatch, case):
    body = raw(event("cs_sim_x", method="gcash"))
    now = time.time()
    header = gateway.sign_event(body, int(now))
    if case == "tampered_body":
        body = raw(event("cs_sim_x", method="card"))
    elif case == "wrong_secret":
        monkeypatch.setenv("SIMULATED_GATEWAY_SECRET", "another-secret")
        header = gateway.sign_event(body, int(now))
        monkeypatch.setenv("SIMULATED_GATEWAY_SECRET", SECRET)
    elif case == "old_timestamp":
        header = gateway.sign_event(body, int(now) - 301)
    elif case == "future_timestamp":
        header = gateway.sign_event(body, int(now) + 301)
    elif case == "missing_header":
        header = None
    elif case == "garbage_header":
        header = "not a signature"
    elif case == "missing_te":
        header = f"t={int(now)}"
    assert gateway.verify_event(header, body, now=now) is False


def test_five_minutes_of_clock_difference_is_still_accepted(secret):
    body = raw(event("cs_sim_x"))
    now = time.time()
    assert gateway.verify_event(gateway.sign_event(body, int(now) - 299), body, now=now) is True


def test_a_missing_secret_or_another_provider_is_unavailable(monkeypatch):
    body = raw(event("cs_sim_x"))
    monkeypatch.delenv("SIMULATED_GATEWAY_SECRET", raising=False)
    monkeypatch.setenv("PAYMENT_PROVIDER", "simulated")
    with pytest.raises(gateway.GatewayUnavailable):
        gateway.verify_event("t=1,te=00", body)
    monkeypatch.setenv("SIMULATED_GATEWAY_SECRET", SECRET)
    monkeypatch.setenv("PAYMENT_PROVIDER", "paymongo")
    with pytest.raises(gateway.GatewayUnavailable):
        gateway.sign_event(body, 1)


def test_the_checkout_expiry_defaults_to_30_minutes(monkeypatch):
    monkeypatch.delenv("CHECKOUT_EXPIRY_MINUTES", raising=False)
    assert gateway.checkout_expiry_minutes() == 30
    monkeypatch.setenv("CHECKOUT_EXPIRY_MINUTES", "not a number")
    assert gateway.checkout_expiry_minutes() == 30
    monkeypatch.setenv("CHECKOUT_EXPIRY_MINUTES", "15")
    assert gateway.checkout_expiry_minutes() == 15


@pytest.fixture
def client(monkeypatch):
    async def signed_in(authorization: str = Header(None)):
        if not authorization:
            raise main.HTTPException(status_code=401, detail="Sign in.")
        return authorization.removeprefix("Bearer ")

    main.app.dependency_overrides[main.get_authenticated_user_id] = signed_in
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_without_a_secret_the_gateway_answers_503_with_a_plain_message(client, monkeypatch):
    monkeypatch.setenv("PAYMENT_PROVIDER", "simulated")
    monkeypatch.delenv("SIMULATED_GATEWAY_SECRET", raising=False)
    student = {"Authorization": "Bearer 00000000-0000-4000-8000-0000000000b2"}
    checkout = client.post("/api/payments/checkout", json={"credit_amount": 5}, headers=student)
    assert checkout.status_code == 503 and checkout.json() == {"detail": UNAVAILABLE}
    pay = client.post("/api/payments/cs_sim_" + "0" * 32 + "/pay", json={"method": "gcash"}, headers=student)
    assert pay.status_code == 503 and pay.json() == {"detail": UNAVAILABLE}
    hook = post_webhook(client, raw(event("cs_sim_x")), "t=1,te=00")
    assert hook.status_code == 503 and hook.json() == {"detail": UNAVAILABLE}


def test_another_provider_is_not_used_by_the_simulated_gateway(client, monkeypatch, secret):
    monkeypatch.setenv("PAYMENT_PROVIDER", "paymongo")
    response = client.post("/api/payments/checkout", json={"credit_amount": 5},
                           headers={"Authorization": "Bearer 00000000-0000-4000-8000-0000000000b2"})
    assert response.status_code == 503 and response.json() == {"detail": UNAVAILABLE}


# ----------------------------------------------------------------------------------------------------------------------------
# The flows, on the real SQL of migrations 019 to 021.
# ----------------------------------------------------------------------------------------------------------------------------
def checkout(app, user, credits=5, **extra):
    response = app.call("POST", "/api/payments/checkout", user, json={"credit_amount": credits, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def session_status(app, user, session):
    return app.call("GET", f"/api/payments/{session}", user)


def credits_of(app, user):
    return app.call("GET", "/api/credits/balance", user).json()["balance"]


def send_event(app, payload):
    """A correctly signed webhook call, as the gateway would send it."""
    body = raw(payload)
    return app.client.post("/api/payments/webhook", content=body,
                           headers={gateway.SIGNATURE_HEADER: gateway.sign_event(body, int(time.time()))})


def test_checkout_creates_a_pending_session_with_no_credits(app, secret):
    session = checkout(app, app.db.student, credits=5)
    assert session["session_id"].startswith("cs_sim_") and len(session["session_id"]) == len("cs_sim_") + 32
    assert session["checkout_url"] == f"/pay/{session['session_id']}" and session["status"] == "pending"
    assert session["amount"] == 125.0 and session["credits"] == 5 and session["return_to"] == "web"
    assert credits_of(app, app.db.student) == 0


def test_the_return_to_app_is_kept_and_the_url_stays_the_same(app, secret):
    session = checkout(app, app.db.student, credits=1, return_to="app")
    assert session["checkout_url"] == f"/pay/{session['session_id']}" and session["return_to"] == "app"
    assert session_status(app, app.db.student, session["session_id"]).json()["return_to"] == "app"


def test_each_package_gives_its_credits_and_price_and_the_client_cannot_change_them(app, secret):
    for credits, amount in ((1, 25.0), (5, 125.0), (20, 450.0), (50, 1000.0)):
        session = checkout(app, app.db.student, credits=credits, amount=1, credits_granted=999, price=0)
        assert (session["credits"], session["amount"]) == (credits, amount)
    assert app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 7}).status_code == 422
    assert app.call("POST", "/api/payments/checkout", app.db.student, json={"credit_amount": 5, "return_to": "tv"}).status_code == 422


def test_pay_adds_the_package_credits_and_returns_the_new_balance(app, secret):
    session = checkout(app, app.db.student, credits=20)["session_id"]
    response = app.call("POST", f"/api/payments/{session}/pay", app.db.student, json={"method": "maya"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "paid" and body["method"] == "maya" and body["balance"] == 20 and body["credits"] == 20
    assert body["paid_at"] and body["amount"] == 450.0
    assert credits_of(app, app.db.student) == 20


def test_pay_twice_and_a_replayed_webhook_add_credits_once(app, secret):
    session = checkout(app, app.db.student, credits=5)["session_id"]
    replay = event(session, event_id="evt_sim_" + "a" * 32)
    assert send_event(app, replay).json() == {"received": True, "processed": True, "credited": True, "session_id": session}
    assert send_event(app, replay).json() == {"received": True, "processed": True, "credited": False, "session_id": session}
    assert credits_of(app, app.db.student) == 5
    paid_again = app.call("POST", f"/api/payments/{session}/pay", app.db.student, json={"method": "gcash"})
    assert paid_again.status_code == 200 and paid_again.json()["balance"] == 5
    assert send_event(app, event(session)).json()["credited"] is False   # a new event for the same checkout
    assert credits_of(app, app.db.student) == 5


def test_a_valid_signed_webhook_adds_the_credits_once(app, secret):
    session = checkout(app, app.db.student, credits=1)["session_id"]
    response = send_event(app, event(session, method="gcash", amount=2500))
    assert response.status_code == 200 and response.json()["credited"] is True
    assert session_status(app, app.db.student, session).json()["status"] == "paid"
    assert credits_of(app, app.db.student) == 1


@pytest.mark.parametrize("case", ["tampered_body", "wrong_secret", "old_timestamp", "missing_header"])
def test_a_bad_webhook_is_refused_and_adds_nothing(app, secret, case):
    session = checkout(app, app.db.student, credits=5)["session_id"]
    payload = event(session)
    body = raw(payload)
    header = gateway.sign_event(body, int(time.time()))
    if case == "tampered_body":
        body = raw({**payload, "method": "card"})
    elif case == "wrong_secret":
        header = f"t={int(time.time())},te={'0' * 64}"
    elif case == "old_timestamp":
        header = gateway.sign_event(body, int(time.time()) - 400)
    elif case == "missing_header":
        header = ""
    response = app.client.post("/api/payments/webhook", content=body, headers={gateway.SIGNATURE_HEADER: header})
    assert response.status_code == 401
    assert session_status(app, app.db.student, session).json()["status"] == "pending"
    assert credits_of(app, app.db.student) == 0


def test_a_webhook_for_an_unknown_session_is_not_found(app, secret):
    assert send_event(app, event("cs_sim_" + "f" * 32)).status_code == 404


def test_a_webhook_whose_amount_does_not_match_the_checkout_adds_nothing(app, secret):
    session = checkout(app, app.db.student, credits=5)["session_id"]
    response = send_event(app, event(session, amount=100))
    assert response.status_code == 422 and credits_of(app, app.db.student) == 0


def test_another_students_session_is_refused_with_404(app, secret):
    stranger = str(uuid.uuid4())
    session = checkout(app, app.db.student, credits=5)["session_id"]
    assert app.call("GET", f"/api/payments/{session}", stranger).status_code == 404
    assert app.call("POST", f"/api/payments/{session}/pay", stranger, json={"method": "gcash"}).status_code == 404
    assert app.call("POST", f"/api/payments/{session}/cancel", stranger).status_code == 404
    assert session_status(app, app.db.student, session).json()["status"] == "pending"
    assert credits_of(app, app.db.student) == 0


def test_an_expired_session_is_refused_and_adds_nothing(app, secret):
    session = checkout(app, app.db.student, credits=5)["session_id"]
    with psycopg.connect(app.db.uri, autocommit=True) as conn:   # the test sets the clock back
        conn.execute("UPDATE public.pymt_txn SET pymt_txn_gateway_expires_at = now() - interval '1 minute'"
                     " WHERE pymt_txn_gateway_session_id = %s", (session,))
    assert session_status(app, app.db.student, session).json()["status"] == "expired"
    paid = app.call("POST", f"/api/payments/{session}/pay", app.db.student, json={"method": "gcash"})
    assert paid.status_code == 409 and paid.json() == {"detail": EXPIRED}
    assert send_event(app, event(session)).status_code == 409
    assert app.call("POST", f"/api/payments/{session}/cancel", app.db.student).json()["status"] == "expired"
    assert credits_of(app, app.db.student) == 0


def test_a_cancelled_session_is_refused_and_a_paid_one_cannot_be_cancelled(app, secret):
    cancelled = checkout(app, app.db.student, credits=5)["session_id"]
    body = app.call("POST", f"/api/payments/{cancelled}/cancel", app.db.student).json()
    assert body["status"] == "cancelled" and body["balance"] == 0
    paid_attempt = app.call("POST", f"/api/payments/{cancelled}/pay", app.db.student, json={"method": "gcash"})
    assert paid_attempt.status_code == 409 and paid_attempt.json() == {"detail": CANCELLED}
    assert send_event(app, event(cancelled)).status_code == 409

    paid = checkout(app, app.db.student, credits=5)["session_id"]
    app.call("POST", f"/api/payments/{paid}/pay", app.db.student, json={"method": "card"})
    refused = app.call("POST", f"/api/payments/{paid}/cancel", app.db.student)
    assert refused.status_code == 409 and refused.json() == {"detail": ALREADY_PAID}
    assert session_status(app, app.db.student, paid).json()["status"] == "paid"
    assert credits_of(app, app.db.student) == 5


def test_a_pay_step_with_an_unknown_method_is_refused(app, secret):
    session = checkout(app, app.db.student, credits=5)["session_id"]
    assert app.call("POST", f"/api/payments/{session}/pay", app.db.student, json={"method": "paypal"}).status_code == 422
    assert credits_of(app, app.db.student) == 0


def test_malformed_session_ids_are_not_found(app, secret):
    for value in ("nope", "cs_sim_zz", "cs_sim_" + "a" * 31 + "/x"):
        assert app.call("GET", f"/api/payments/{value}", app.db.student).status_code == 404


def test_simultaneous_completions_add_the_credits_once(app, secret, db):
    session = checkout(app, app.db.student, credits=20)["session_id"]
    import psycopg
    results, errors = [], []

    def complete():
        try:
            with psycopg.connect(db.uri, autocommit=True) as conn:
                conn.execute("SET ROLE service_role")
                results.append(conn.execute("SELECT public.complete_gateway_purchase(%s, %s, %s)",
                                            (session, f"evt_sim_{uuid.uuid4().hex}", "gcash")).fetchone()[0])
        except Exception as error:   # a loser may be refused; it must never add credits twice
            errors.append(error)

    threads = [threading.Thread(target=complete) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors and sum(1 for r in results if r["credited"]) == 1
    assert credits_of(app, app.db.student) == 20


def test_the_browser_roles_cannot_reach_the_gateway_functions(db):
    from tests.test_payment_review_db import raises
    session = "cs_sim_" + "b" * 32
    for role in ("authenticated", "anon"):
        raises(db, "permission denied", "SELECT public.complete_gateway_purchase(%s, %s, 'gcash')", session, "evt_x", role=role)
        raises(db, "permission denied", "SELECT public.expire_gateway_checkouts(now())", role=role)


# ----------------------------------------------------------------------------------------------------------------------------
# Migration 021 itself: it runs twice, leaves old receipts alone, and its undo goes back to 020.
# ----------------------------------------------------------------------------------------------------------------------------
M021_UNDO = (ROOT / "migrations" / "021_simulated_gateway_undo.sql").read_text(encoding="utf-8")


def test_migration_021_runs_twice_and_leaves_an_old_receipt_as_it_was(server):
    import psycopg
    from tests.test_payment_review_db import make_box, purchase
    box = make_box(server, [M019, M020])
    receipt, _ = purchase(box, credits=5)
    columns = ("pymt_txn_status, pymt_txn_credits, pymt_txn_amount, pymt_txn_provider, pymt_txn_proof_reference, "
               "pymt_txn_review_state, pymt_txn_proof_file_path")
    def snapshot():
        with psycopg.connect(box.uri, autocommit=True) as conn:
            return conn.execute(f"SELECT {columns} FROM public.pymt_txn WHERE pymt_txn_id = %s", (receipt,)).fetchone()
    before = snapshot()
    with psycopg.connect(box.uri, autocommit=True) as conn:
        conn.execute(M021)
        conn.execute(M021)
    assert snapshot() == before
    with psycopg.connect(box.uri, autocommit=True) as conn:
        gateway_columns = conn.execute("SELECT pymt_txn_gateway_session_id, pymt_txn_gateway_status FROM public.pymt_txn"
                                       " WHERE pymt_txn_id = %s", (receipt,)).fetchone()
    assert gateway_columns == (None, None)


def test_the_undo_returns_to_020_and_keeps_the_ledger(server):
    import psycopg
    from tests.test_payment_review_db import make_box
    box = make_box(server, [M019, M020, M021])
    with psycopg.connect(box.uri, autocommit=True) as conn:
        conn.execute("SET ROLE service_role")
        session = "cs_sim_" + uuid.uuid4().hex
        txn = conn.execute("SELECT public.create_gateway_checkout(%s, 5, 125.0, %s, now() + interval '1 hour', 'web')",
                           (box.student, session)).fetchone()[0]["pymt_txn_id"]
        conn.execute("SELECT public.complete_gateway_purchase(%s, %s, 'gcash')", (session, "evt_sim_undo"))
    with psycopg.connect(box.uri, autocommit=True) as conn:
        conn.execute(M021_UNDO)
    with psycopg.connect(box.uri, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM information_schema.columns WHERE table_name = 'pymt_txn'"
                            " AND column_name LIKE 'pymt_txn_gateway%'").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM pg_proc WHERE proname IN ('complete_gateway_purchase',"
                            " 'create_gateway_checkout')").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM public.payment_audit WHERE payment_audit_action LIKE 'gateway_%'").fetchone()[0] == 0
        assert conn.execute("SELECT public.get_credit_balance(%s)", (box.student,)).fetchone()[0] == 5   # ledger kept
        assert conn.execute("SELECT count(*) FROM public.credit_ledger WHERE pymt_txn_id = %s", (txn,)).fetchone()[0] == 0
    with psycopg.connect(box.uri, autocommit=True) as conn:
        conn.execute(M021)   # and forward again
        assert conn.execute("SELECT count(*) FROM pg_proc WHERE proname = 'complete_gateway_purchase'").fetchone()[0] == 1
