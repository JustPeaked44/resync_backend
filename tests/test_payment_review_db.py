"""Migrations 019 and 020 on a real PostgreSQL: a purchase adds its credits at once, an administrator reviews it afterwards, a
rejection takes back the unused credits, and a reference number is used once.

Skipped unless the embedded PostgreSQL is installed (pip install pgserver "psycopg[binary]"). It never touches Supabase."""
import threading
import uuid
from pathlib import Path

import pytest

pgserver = pytest.importorskip("pgserver")
psycopg = pytest.importorskip("psycopg")

ROOT = Path(__file__).parent.parent
BASE = (Path(__file__).parent / "fixtures" / "payment_base.sql").read_text(encoding="utf-8")
M019 = (ROOT / "migrations" / "019_payment_verification.sql").read_text(encoding="utf-8")
M020 = (ROOT / "migrations" / "020_instant_credits.sql").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    instance = pgserver.get_server(str(tmp_path_factory.mktemp("pg")), cleanup_mode="stop")
    yield instance
    instance.cleanup()


def make_box(server, scripts):
    """A fresh database: the base tables, then the given scripts in order, plus one student and one administrator."""
    name = "t" + uuid.uuid4().hex
    with psycopg.connect(server.get_uri(), autocommit=True) as admin_conn:
        admin_conn.execute(f"CREATE DATABASE {name}")
    uri = server.get_uri(name)
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute(BASE)
        for script in scripts:
            conn.execute(script)
    box = type("Box", (), {})()
    box.uri, box.student, box.admin = uri, str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(uri, autocommit=True) as conn:
        for user in (box.student, box.admin):
            conn.execute('INSERT INTO public."user" (user_id, user_email) VALUES (%s, %s)', (user, f"{user}@x.test"))
        conn.execute("INSERT INTO public.admin_user (user_id) VALUES (%s)", (box.admin,))
    return box


@pytest.fixture
def db(server):
    """Migration 019, then 020: each run twice, as a database owner might."""
    return make_box(server, [M019, M019, M020, M020])


def connect(db, role="service_role"):
    conn = psycopg.connect(db.uri, autocommit=True)
    if role:
        conn.execute(f"SET ROLE {role}")
    return conn


def purchase(db, credits=5, method="gcash", reference=None, user=None, amount=None):
    """Submits a purchase through the function the server calls. Returns (pymt_txn_id, the function's result)."""
    txn = str(uuid.uuid4())
    proof = method != "card"
    if proof and reference is None:
        reference = "REF" + txn[:8]
    with connect(db) as conn:
        result = conn.execute(
            "SELECT public.submit_instant_purchase(%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (user or db.student, txn, credits, amount if amount is not None else credits * 25.0, method,
             method if proof else None, reference if proof else None, "Payer" if proof else None,
             f"{txn}.png" if proof else None)).fetchone()[0]
    return txn, result


def review_request(db, reference, credits=5):
    """A purchase as migration 019 records it, waiting for approval (only possible before 020)."""
    txn = str(uuid.uuid4())
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO public.pymt_txn (pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount, pymt_txn_provider,"
            " pymt_txn_needs_review, pymt_txn_proof_method, pymt_txn_proof_reference, pymt_txn_proof_file_path)"
            " VALUES (%s, %s, 'pending', %s, %s, 'gcash', true, 'gcash', %s, %s)",
            (txn, db.student, credits, credits * 25, reference, f"{txn}.png"))
    return txn


def one(db, sql, *args):
    with connect(db) as conn:
        return conn.execute(sql, args).fetchone()[0]


def balance(db, user=None):
    return one(db, "SELECT public.get_credit_balance(%s)", user or db.student)


def confirm(db, txn, admin=None):
    return one(db, "SELECT public.confirm_payment(%s, %s)", admin or db.admin, txn)


def reject(db, txn, reason="The reference number does not match.", admin=None):
    return one(db, "SELECT public.reject_payment(%s, %s, %s)", admin or db.admin, txn, reason)


def debit(db, credits, user=None):
    """A scan uses credits: the server's ledger row for it."""
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO public.credit_ledger (user_id, credit_ledger_kind, credit_ledger_delta, credit_ledger_balance_after,"
            " credit_ledger_idempotency_key) VALUES (%s, 'debit', %s, public.get_credit_balance(%s) - %s, %s)",
            (user or db.student, -credits, user or db.student, credits, f"debit:{uuid.uuid4()}"))


def raises(db, code, sql, *args, role="service_role"):
    with connect(db, role) as conn, pytest.raises(psycopg.Error) as error:
        conn.execute(sql, args)
    assert code in str(error.value), str(error.value)


def test_a_purchase_adds_its_credits_at_once_and_only_once(db):
    txn, result = purchase(db, credits=5)
    assert result == {"status": "paid", "credited": True, "balance": 5}
    assert balance(db) == 5
    assert one(db, "SELECT pymt_txn_review_state FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == "unreviewed"
    assert one(db, "SELECT count(*) FROM public.credit_ledger WHERE pymt_txn_id = %s", txn) == 1
    with connect(db, None) as conn:   # the purchase function itself is not granted to the server role: a repeat adds nothing
        assert conn.execute("SELECT public.add_purchase_credits(%s, 5, %s)", (db.student, txn)).fetchone()[0] == 5
    assert balance(db) == 5


def test_a_failed_credit_leaves_a_failed_purchase_and_no_credits(db):
    txn, result = purchase(db, credits=0)   # no package has 0 credits: the credit step fails inside the function
    assert result["status"] == "failed" and result["credited"] is False and "INVALID_AMOUNT" in result["error"]
    assert one(db, "SELECT pymt_txn_status FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == "failed"
    assert one(db, "SELECT pymt_txn_review_state FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == "not_required"
    assert one(db, "SELECT count(*) FROM public.credit_ledger WHERE pymt_txn_id = %s", txn) == 0
    assert balance(db) == 0
    assert one(db, "SELECT payment_audit_action FROM public.payment_audit WHERE pymt_txn_id = %s"
                   " ORDER BY payment_audit_id DESC LIMIT 1", txn) == "failed"


def test_confirm_adds_nothing_and_is_audited_once(db):
    txn, _ = purchase(db, credits=5)
    assert confirm(db, txn) == {"status": "paid", "changed": True, "credited": False, "balance": 5}
    assert confirm(db, txn) == {"status": "paid", "changed": False, "credited": False, "balance": 5}
    assert balance(db) == 5
    assert one(db, "SELECT string_agg(payment_audit_action, ',' ORDER BY payment_audit_id) FROM public.payment_audit"
                   " WHERE pymt_txn_id = %s", txn) == "submitted,confirmed"
    assert one(db, "SELECT pymt_txn_reviewed_by::text FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == db.admin


def test_reject_takes_back_only_the_unused_credits_of_that_purchase(db):
    txn, _ = purchase(db, credits=20)
    debit(db, 5)
    assert balance(db) == 15
    assert reject(db, txn, "Blurry receipt") == {"status": "rejected", "changed": True, "credited": False,
                                                 "credits_taken_back": 15, "balance": 0}
    assert balance(db) == 0
    assert one(db, "SELECT credit_ledger_delta FROM public.credit_ledger WHERE credit_ledger_idempotency_key = %s",
               f"reject:{txn}") == -15
    assert one(db, "SELECT pymt_txn_reject_reason FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == "Blurry receipt"
    assert one(db, "SELECT payment_audit_credits_reversed FROM public.payment_audit WHERE pymt_txn_id = %s"
                   " AND payment_audit_action = 'rejected'", txn) == 15
    assert reject(db, txn, "Blurry receipt") == {"status": "rejected", "changed": False, "credited": False,
                                                 "credits_taken_back": 15, "balance": 0}
    assert balance(db) == 0
    assert one(db, "SELECT count(*) FROM public.credit_ledger WHERE credit_ledger_idempotency_key = %s", f"reject:{txn}") == 1


def test_reject_when_every_credit_was_used_takes_back_nothing(db):
    txn, _ = purchase(db, credits=20)
    debit(db, 20)
    assert reject(db, txn)["credits_taken_back"] == 0
    assert balance(db) == 0


def test_reject_never_takes_the_balance_below_zero(db):
    txn, _ = purchase(db, credits=20)
    debit(db, 19)
    assert reject(db, txn)["credits_taken_back"] == 1
    assert balance(db) == 0


def test_a_decided_purchase_cannot_be_decided_the_other_way(db):
    rejected, _ = purchase(db, credits=5)
    reject(db, rejected)
    raises(db, "ALREADY_DECIDED", "SELECT public.confirm_payment(%s, %s)", db.admin, rejected)
    confirmed, _ = purchase(db, credits=20)
    confirm(db, confirmed)
    raises(db, "ALREADY_DECIDED", "SELECT public.reject_payment(%s, %s, %s)", db.admin, confirmed, "too late")
    assert balance(db) == 20   # the rejected 5 were taken back; the confirmed 20 stay


def test_a_failed_purchase_has_nothing_to_review(db):
    txn, _ = purchase(db, credits=0)
    raises(db, "NOT_REVIEWABLE", "SELECT public.confirm_payment(%s, %s)", db.admin, txn)
    raises(db, "NOT_REVIEWABLE", "SELECT public.reject_payment(%s, %s, %s)", db.admin, txn, "nothing here")


def test_only_an_administrator_reviews_and_never_their_own_purchase(db):
    txn, _ = purchase(db, credits=5)
    raises(db, "NOT_ADMIN", "SELECT public.confirm_payment(%s, %s)", db.student, txn)
    raises(db, "NOT_ADMIN", "SELECT public.reject_payment(%s, %s, %s)", db.student, txn, "nope nope")
    mine, _ = purchase(db, credits=5, user=db.admin)
    raises(db, "OWN_PAYMENT", "SELECT public.confirm_payment(%s, %s)", db.admin, mine)
    raises(db, "OWN_PAYMENT", "SELECT public.reject_payment(%s, %s, %s)", db.admin, mine, "my own")
    assert balance(db) == 5 and balance(db, db.admin) == 5


def test_a_reject_reason_is_three_to_500_characters(db):
    txn, _ = purchase(db, credits=5)
    for reason in ("", "  ", "no", "x" * 501):
        raises(db, "REASON_REQUIRED", "SELECT public.reject_payment(%s, %s, %s)", db.admin, txn, reason)
    assert reject(db, txn, "x" * 500)["status"] == "rejected"
    assert balance(db) == 0


def test_two_reviews_at_the_same_moment_act_once(db):
    txn, _ = purchase(db, credits=20)
    results, errors = [], []

    def click():
        try:
            results.append(confirm(db, txn))
        except Exception as error:   # a loser may be refused; it must never change anything twice
            errors.append(error)

    threads = [threading.Thread(target=click) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors and sum(result["changed"] for result in results) == 1
    assert balance(db) == 20


def test_a_reference_number_is_used_once_across_spacing_case_and_dashes(db):
    purchase(db, credits=5, reference="GC-12345")
    for reference in ("GC-12345", " gc 12345 ", "GC12345", "gc--1-2345"):
        with pytest.raises(psycopg.errors.UniqueViolation):
            purchase(db, credits=5, reference=reference)
    assert balance(db) == 5


def test_a_rejected_purchase_keeps_its_reference_number(db):
    txn, _ = purchase(db, credits=5, reference="GC-777")
    reject(db, txn)
    with pytest.raises(psycopg.errors.UniqueViolation):
        purchase(db, credits=5, reference="gc777")


def test_the_database_refuses_card_and_a_purchase_without_its_receipt(db):
    raises(db, "PAYMENT_METHOD_NOT_ALLOWED",
           "SELECT public.submit_instant_purchase(%s, %s, 5, 125.0, 'card', NULL, NULL, NULL, NULL)", db.student, str(uuid.uuid4()))
    raises(db, "PAYMENT_METHOD_NOT_ALLOWED",
           "SELECT public.submit_instant_purchase(%s, %s, 5, 125.0, 'simulated', NULL, 'REF1', NULL, 'x.png')", db.student, str(uuid.uuid4()))
    raises(db, "PROOF_REQUIRED",
           "SELECT public.submit_instant_purchase(%s, %s, 5, 125.0, 'gcash', 'gcash', NULL, NULL, 'x.png')", db.student, str(uuid.uuid4()))
    raises(db, "PROOF_REQUIRED",
           "SELECT public.submit_instant_purchase(%s, %s, 5, 125.0, 'gcash', 'gcash', 'REF1', NULL, '  ')", db.student, str(uuid.uuid4()))
    assert one(db, "SELECT count(*) FROM public.pymt_txn WHERE user_id = %s", db.student) == 0
    assert balance(db) == 0


def test_the_guard_locks_the_money_and_the_decisions(db):
    txn, _ = purchase(db, credits=1)
    for change in ("pymt_txn_credits = 50", "pymt_txn_amount = 1", "pymt_txn_proof_reference = 'OTHER'",
                   "pymt_txn_proof_file_path = 'x.png'", "pymt_txn_needs_review = false"):
        raises(db, "PAYMENT_IS_LOCKED", f"UPDATE public.pymt_txn SET {change} WHERE pymt_txn_id = %s", txn)
    raises(db, "PAYMENT_DECIDED_ONLY_BY_ADMIN", "UPDATE public.pymt_txn SET pymt_txn_status = 'rejected' WHERE pymt_txn_id = %s", txn)
    raises(db, "PAYMENT_DECIDED_ONLY_BY_ADMIN",
           "UPDATE public.pymt_txn SET pymt_txn_review_state = 'confirmed' WHERE pymt_txn_id = %s", txn)
    raises(db, "PAYMENT_NEEDS_APPROVAL", "SELECT public.purchase_credits(%s, 50, %s, 'forge')", db.student, txn)
    raises(db, "PAYMENT_MUST_START_PENDING",
           "INSERT INTO public.pymt_txn (pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount,"
           " pymt_txn_needs_review, pymt_txn_review_state) VALUES (%s, %s, 'paid', 50, 1000, true, 'confirmed')",
           str(uuid.uuid4()), db.student)
    assert balance(db) == 1


def test_browsers_cannot_reach_the_money_functions_or_the_tables(db):
    txn, _ = purchase(db, credits=5)
    for role in ("authenticated", "anon"):
        for sql, args in [
            ("SELECT public.submit_instant_purchase(%s, %s, 5, 125.0, 'card', NULL, NULL, NULL, NULL)", (db.student, str(uuid.uuid4()))),
            ("SELECT public.confirm_payment(%s, %s)", (db.admin, txn)),
            ("SELECT public.reject_payment(%s, %s, %s)", (db.admin, txn, "forged reason")),
            ("SELECT public.add_purchase_credits(%s, 100, %s)", (db.student, txn)),
            ("UPDATE public.pymt_txn SET pymt_txn_status = 'paid' WHERE pymt_txn_id = %s", (txn,)),
            ("SELECT * FROM public.admin_user", ()),
            ("SELECT * FROM public.payment_audit", ()),
        ]:
            raises(db, "permission denied", sql, *args, role=role)
    assert balance(db) == 5


def test_the_audit_cannot_be_rewritten_or_deleted(db):
    purchase(db, credits=5)
    raises(db, "permission denied", "DELETE FROM public.payment_audit")
    raises(db, "AUDIT_APPEND_ONLY", "UPDATE public.payment_audit SET payment_audit_reason = 'x'", role=None)


def test_purchases_from_before_the_review_flow_still_work(db):
    """Until the new backend is deployed, the old one inserts rows without review and credits them as before."""
    txn = str(uuid.uuid4())
    with connect(db) as conn:
        conn.execute("INSERT INTO public.pymt_txn (pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount,"
                     " pymt_txn_provider) VALUES (%s, %s, 'pending', 5, 125, 'card')", (txn, db.student))
    assert one(db, "SELECT public.purchase_credits(%s, 5, %s, %s)", db.student, txn, f"purchase:{txn}") == 5
    with connect(db) as conn:
        conn.execute("UPDATE public.pymt_txn SET pymt_txn_status = 'paid' WHERE pymt_txn_id = %s", (txn,))
    assert balance(db) == 5
    assert one(db, "SELECT pymt_txn_review_state FROM public.pymt_txn WHERE pymt_txn_id = %s", txn) == "not_required"


def test_020_credits_the_requests_019_left_waiting_and_states_the_rest(server):
    box = make_box(server, [M019])
    waiting = review_request(box, "GC-WAIT", credits=5)
    approved = review_request(box, "GC-OK", credits=20)
    one(box, "SELECT public.approve_payment(%s, %s)", box.admin, approved)
    rejected = review_request(box, "GC-NO", credits=1)
    reject(box, rejected, "Not a receipt")
    assert balance(box) == 20
    for _ in range(2):   # run twice: the second run changes nothing
        with connect(box, None) as conn:
            conn.execute(M020)
        assert balance(box) == 25
    assert one(box, "SELECT pymt_txn_status || '/' || pymt_txn_review_state FROM public.pymt_txn WHERE pymt_txn_id = %s",
               waiting) == "paid/unreviewed"
    assert one(box, "SELECT pymt_txn_status || '/' || pymt_txn_review_state FROM public.pymt_txn WHERE pymt_txn_id = %s",
               approved) == "paid/confirmed"
    assert one(box, "SELECT pymt_txn_status || '/' || pymt_txn_review_state || '/' || pymt_txn_credits_reversed"
                    " FROM public.pymt_txn WHERE pymt_txn_id = %s", rejected) == "rejected/rejected/0"
    assert one(box, "SELECT count(*) FROM public.credit_ledger WHERE credit_ledger_idempotency_key = %s",
               f"purchase:{waiting}") == 1


def test_020_stops_before_changing_anything_when_references_collide(server):
    box = make_box(server, [M019])
    reject(box, review_request(box, "GC-1"), "Wrong amount")
    reject(box, review_request(box, "gc1"), "Wrong amount")   # 019 only watches waiting and approved requests
    with connect(box, None) as conn, pytest.raises(psycopg.Error) as error:
        conn.execute(M020)
    assert "DUPLICATE_REFERENCES" in str(error.value) and "GC1" in str(error.value)
    assert one(box, "SELECT count(*) FROM pg_indexes WHERE indexname = 'pymt_txn_reference_once'"
                    " AND indexdef LIKE '%%lower(btrim%%'") == 1
