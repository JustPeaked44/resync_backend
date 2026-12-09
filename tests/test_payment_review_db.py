"""Migration 019 on a real PostgreSQL: a payment adds credits only when an administrator approves it, exactly once.

Skipped unless the embedded PostgreSQL is installed (pip install pgserver "psycopg[binary]"). It never touches Supabase."""
import threading
import uuid
from pathlib import Path

import pytest

pgserver = pytest.importorskip("pgserver")
psycopg = pytest.importorskip("psycopg")

ROOT = Path(__file__).parent.parent
BASE = (Path(__file__).parent / "fixtures" / "payment_base.sql").read_text(encoding="utf-8")
MIGRATION = (ROOT / "migrations" / "019_payment_verification.sql").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    instance = pgserver.get_server(str(tmp_path_factory.mktemp("pg")), cleanup_mode="stop")
    yield instance
    instance.cleanup()


@pytest.fixture
def db(server):
    """A fresh database with the base tables and migration 019, plus one student and one administrator."""
    name = "t" + uuid.uuid4().hex
    with psycopg.connect(server.get_uri(), autocommit=True) as admin_conn:
        admin_conn.execute(f"CREATE DATABASE {name}")
    uri = server.get_uri(name)
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute(BASE)
        conn.execute(MIGRATION)
        conn.execute(MIGRATION)   # running it twice is harmless
    box = type("Box", (), {})()
    box.uri, box.student, box.admin = uri, str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(uri, autocommit=True) as conn:
        for user in (box.student, box.admin):
            conn.execute('INSERT INTO public."user" (user_id, user_email) VALUES (%s, %s)', (user, f"{user}@x.test"))
        conn.execute("INSERT INTO public.admin_user (user_id) VALUES (%s)", (box.admin,))
    return box


def connect(db, role="service_role"):
    conn = psycopg.connect(db.uri, autocommit=True)
    if role:
        conn.execute(f"SET ROLE {role}")
    return conn


def submit(db, credits=5, method="gcash", reference=None, user=None, needs_review=True, status="pending"):
    txn = str(uuid.uuid4())
    reference = reference if reference is not None else (None if method == "card" else "REF" + txn[:8])
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO public.pymt_txn (pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount, pymt_txn_provider,"
            " pymt_txn_needs_review, pymt_txn_proof_method, pymt_txn_proof_reference, pymt_txn_proof_file_path)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (txn, user or db.student, status, credits, credits * 25, method, needs_review,
             None if method == "card" else method, reference, None if method == "card" else f"{txn}.png"))
    return txn


def one(db, sql, *args):
    with connect(db) as conn:
        return conn.execute(sql, args).fetchone()[0]


def balance(db, user=None):
    return one(db, "SELECT public.get_credit_balance(%s)", user or db.student)


def approve(db, txn, admin=None):
    return one(db, "SELECT public.approve_payment(%s, %s)", admin or db.admin, txn)


def reject(db, txn, reason="The reference number does not match.", admin=None):
    return one(db, "SELECT public.reject_payment(%s, %s, %s)", admin or db.admin, txn, reason)


def raises(db, code, sql, *args, role="service_role"):
    with connect(db, role) as conn, pytest.raises(psycopg.Error) as error:
        conn.execute(sql, args)
    assert code in str(error.value), str(error.value)


def test_a_new_request_is_pending_and_adds_nothing(db):
    txn = submit(db)
    assert balance(db) == 0
    assert one(db, "SELECT pymt_txn_status FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == "pending"
    assert one(db, "SELECT payment_audit_action FROM public.payment_audit WHERE pymt_txn_id = %s", txn) == "submitted"


def test_approval_credits_exactly_once_and_records_it(db):
    txn = submit(db, credits=5)
    first, second = approve(db, txn), approve(db, txn)
    assert first == {"status": "paid", "credited": True, "balance": 5}
    assert second == {"status": "paid", "credited": False, "balance": 5}
    assert balance(db) == 5
    assert one(db, "SELECT count(*) FROM public.credit_ledger WHERE pymt_txn_id = %s", txn) == 1
    assert one(db, "SELECT pymt_txn_reviewed_by::text FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == db.admin
    assert one(db, "SELECT string_agg(payment_audit_action, ',' ORDER BY payment_audit_id) FROM public.payment_audit"
                   " WHERE pymt_txn_id = %s", txn) == "submitted,approved"


def test_two_approvals_at_the_same_moment_credit_once(db):
    txn = submit(db, credits=20)
    results, errors = [], []

    def click():
        try:
            results.append(approve(db, txn))
        except Exception as error:   # a loser may also be refused; it must never credit
            errors.append(error)

    threads = [threading.Thread(target=click) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(result["credited"] for result in results) == 1 and not errors
    assert balance(db) == 20


def test_rejection_adds_nothing_keeps_the_reason_and_cannot_be_undone(db):
    txn = submit(db)
    assert reject(db, txn, "Blurry receipt") == {"status": "rejected", "credited": False, "balance": 0}
    assert one(db, "SELECT pymt_txn_reject_reason FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == "Blurry receipt"
    raises(db, "ALREADY_DECIDED", "SELECT public.approve_payment(%s, %s)", db.admin, txn)
    raises(db, "ALREADY_DECIDED", "SELECT public.reject_payment(%s, %s, %s)", db.admin, txn, "again")
    assert balance(db) == 0


def test_a_rejection_needs_a_reason(db):
    txn = submit(db)
    for reason in ("", "  ", "no", "x" * 301):
        raises(db, "REASON_REQUIRED", "SELECT public.reject_payment(%s, %s, %s)", db.admin, txn, reason)


def test_only_an_administrator_decides_and_never_their_own_payment(db):
    txn = submit(db)
    raises(db, "NOT_ADMIN", "SELECT public.approve_payment(%s, %s)", db.student, txn)
    raises(db, "NOT_ADMIN", "SELECT public.reject_payment(%s, %s, %s)", db.student, txn, "nope nope")
    mine = submit(db, user=db.admin)
    raises(db, "OWN_PAYMENT", "SELECT public.approve_payment(%s, %s)", db.admin, mine)
    assert balance(db) == 0 and balance(db, db.admin) == 0


def test_browsers_cannot_touch_money_roles_or_the_audit(db):
    txn = submit(db)
    for role in ("authenticated", "anon"):
        for sql, args in [
            ("SELECT public.approve_payment(%s, %s)", (db.admin, txn)),
            ("SELECT public.purchase_credits(%s, 5, %s, 'k')", (db.student, txn)),
            ("UPDATE public.pymt_txn SET pymt_txn_status = 'paid' WHERE pymt_txn_id = %s", (txn,)),
            ("INSERT INTO public.credit_ledger (user_id, credit_ledger_kind, credit_ledger_delta, credit_ledger_balance_after)"
             " VALUES (%s, 'grant', 100, 100)", (db.student,)),
            ("INSERT INTO public.admin_user (user_id) VALUES (%s)", (db.student,)),
            ("SELECT * FROM public.admin_user", ()),
            ("SELECT * FROM public.payment_audit", ()),
        ]:
            raises(db, "permission denied", sql, *args, role=role)
    assert balance(db) == 0


def test_the_server_cannot_make_an_admin_or_rewrite_the_audit(db):
    submit(db)
    raises(db, "permission denied", "INSERT INTO public.admin_user (user_id) VALUES (%s)", db.student)
    raises(db, "permission denied", "DELETE FROM public.payment_audit")
    raises(db, "AUDIT_APPEND_ONLY", "UPDATE public.payment_audit SET payment_audit_reason = 'x'", role=None)


def test_a_request_cannot_be_tampered_with(db):
    txn = submit(db, credits=1)
    for change in ("pymt_txn_credits = 50", "pymt_txn_amount = 1", "pymt_txn_proof_reference = 'OTHER'",
                   "pymt_txn_proof_file_path = 'x.png'", "pymt_txn_needs_review = false"):
        raises(db, "PAYMENT_IS_LOCKED", f"UPDATE public.pymt_txn SET {change} WHERE pymt_txn_id = %s", txn)
    raises(db, "PAYMENT_DECIDED_ONLY_BY_ADMIN", "UPDATE public.pymt_txn SET pymt_txn_status = 'paid' WHERE pymt_txn_id = %s", txn)
    raises(db, "PAYMENT_NEEDS_APPROVAL", "SELECT public.purchase_credits(%s, 50, %s, 'forge')", db.student, txn)
    raises(db, "PAYMENT_MUST_START_PENDING",
           "INSERT INTO public.pymt_txn (pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount, pymt_txn_needs_review)"
           " VALUES (%s, %s, 'paid', 50, 1000, true)", str(uuid.uuid4()), db.student)
    assert balance(db) == 0


def test_duplicate_requests_are_refused_until_the_first_is_rejected(db):
    first = submit(db, reference="GC-12345")
    for reference in ("GC-12345", " gc-12345 "):
        with pytest.raises(psycopg.errors.UniqueViolation):
            submit(db, reference=reference, user=db.admin)
    reject(db, first)
    again = submit(db, reference="GC-12345")   # a rejected reference may be sent again
    approve(db, again)
    with pytest.raises(psycopg.errors.UniqueViolation):
        submit(db, reference="GC-12345")
    submit(db, credits=5, method="card")
    with pytest.raises(psycopg.errors.UniqueViolation):
        submit(db, credits=5, method="card")
    submit(db, credits=20, method="card")


def test_a_decision_that_fails_half_way_changes_nothing(db):
    txn = submit(db, credits=5)
    with connect(db, None) as conn:   # make the ledger insert fail inside approve_payment
        conn.execute("INSERT INTO public.credit_ledger (user_id, credit_ledger_kind, credit_ledger_delta, credit_ledger_balance_after,"
                     " credit_ledger_idempotency_key) VALUES (%s, 'grant', 0, 0, %s)", (db.student, f"purchase:{txn}"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        approve(db, txn)
    assert one(db, "SELECT pymt_txn_status FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == "pending"
    assert one(db, "SELECT count(*) FROM public.payment_audit WHERE pymt_txn_id = %s AND payment_audit_action = 'approved'", txn) == 0
    assert balance(db) == 0


def test_the_ledger_and_balance_stay_consistent_across_many_decisions(db):
    for credits, decide in [(1, "approve"), (5, "reject"), (20, "approve"), (50, "pending")]:
        txn = submit(db, credits=credits)
        if decide == "approve":
            approve(db, txn)
        elif decide == "reject":
            reject(db, txn)
    assert balance(db) == 21
    assert one(db, "SELECT max(credit_ledger_balance_after) FROM public.credit_ledger WHERE user_id = %s", db.student) == 21


def test_the_running_backend_still_works_after_the_migration(db):
    """Until the new backend is deployed, the old one inserts rows without review and credits them as before."""
    txn = submit(db, needs_review=False, method="card")
    assert one(db, "SELECT public.purchase_credits(%s, 5, %s, %s)", db.student, txn, f"purchase:{txn}") == 5
    with connect(db) as conn:
        conn.execute("UPDATE public.pymt_txn SET pymt_txn_status = 'paid' WHERE pymt_txn_id = %s", (txn,))
    assert balance(db) == 5
