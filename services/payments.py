"""Credit purchases through a checkout session (migrations/021_simulated_gateway.sql), and the monitoring view of all purchases.

Credits are added in one place: complete_gateway_purchase, reached only from a verified payment event. The webhook receives
such events from the gateway; the test-mode pay step builds one and runs it through the same verification. Receipt purchases
(migrations 019 and 020) are retired; their rows stay readable."""
import asyncio
import json
import logging
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from services import payment_gateway
from services.credits import credits_service
from services.db_service import DatabasePersistenceService

logger = logging.getLogger("resync.payments")

PHILIPPINE_TIME = timezone(timedelta(hours=8))   # the day boundary for "today" and date filters
PACKAGES = {1: 25.0, 5: 25.0, 20: 22.5, 50: 20.0}   # credits -> price per credit (PHP); the server decides the price
GATEWAY_METHODS = ("gcash", "maya", "card")   # simulated: no money moves
GATEWAY_STATUSES = ("pending", "paid", "cancelled", "expired")
PAID_EVENT = "checkout_session.payment.paid"
STATUSES = ("pending", "approved", "rejected", "failed")    # as the app names them; the database's 'paid' is 'approved'
REVIEW_STATES = ("unreviewed", "confirmed", "rejected", "not_required")
PROOF_BUCKET = "payment-proofs"
PROOF_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "application/pdf": "pdf"}
FIELDS = ("pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount, pymt_txn_provider, pymt_txn_created_at, "
          "pymt_txn_proof_reference, pymt_txn_proof_payer_name, pymt_txn_proof_file_path, pymt_txn_reviewed_at, "
          "pymt_txn_reviewed_by, pymt_txn_reject_reason, pymt_txn_review_state, pymt_txn_credits_reversed, "
          "pymt_txn_gateway_provider, pymt_txn_gateway_session_id, pymt_txn_gateway_status, pymt_txn_gateway_method, "
          "pymt_txn_gateway_return_to, pymt_txn_gateway_expires_at, pymt_txn_gateway_paid_at")
NOT_FOUND = "This checkout was not found."
EXPIRED = "This checkout has expired. Start a new purchase."
CANCELLED = "This checkout was cancelled. Start a new purchase."
ALREADY_PAID = "This checkout is already paid, so it cannot be cancelled."
SIGNATURE_REFUSED = "The signature is missing, wrong or too old."
UNAVAILABLE = "We could not save this payment. Nothing was charged. Please try again."

# A database refusal (raised by a function in migration 021) and the answer it becomes.
REFUSALS = {
    "SESSION_NOT_FOUND": (NOT_FOUND, 404),
    "SESSION_CANCELLED": (CANCELLED, 409),
    "SESSION_EXPIRED": (EXPIRED, 409),
    "ALREADY_PAID": (ALREADY_PAID, 409),
    "METHOD_NOT_ALLOWED": ("Choose GCash, Maya or Card.", 422),
}


class PaymentError(Exception):
    """A refusal the person can act on; `status` is the HTTP code main.py answers with."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def public_status(database_status: Optional[str]) -> Optional[str]:
    return {"paid": "approved"}.get(database_status, database_status)


def parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def philippine_day(value: Any) -> date:
    return parse_time(value).astimezone(PHILIPPINE_TIME).date()


def centavos(amount: Any) -> int:
    return round(float(amount) * 100)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def public_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """A purchase as the app shows it. The storage path stays on the server."""
    is_gateway = bool(row.get("pymt_txn_gateway_session_id"))
    return {
        "pymt_txn_id": row["pymt_txn_id"],
        "reference": f"RS-{str(row['pymt_txn_id'])[:8].upper()}",
        "status": public_status(row["pymt_txn_status"]),
        "credit_amount": row["pymt_txn_credits"],
        "amount": float(row["pymt_txn_amount"] or 0),
        "provider": "simulated" if is_gateway else "receipt",
        "gateway_status": row.get("pymt_txn_gateway_status") if is_gateway else None,
        "method": row.get("pymt_txn_gateway_method") if is_gateway else row.get("pymt_txn_provider"),
        "session_id": row.get("pymt_txn_gateway_session_id"),
        "paid_at": row.get("pymt_txn_gateway_paid_at"),
        "reference_number": row.get("pymt_txn_proof_reference"),
        "payer_name": row.get("pymt_txn_proof_payer_name"),
        "has_proof": bool(row.get("pymt_txn_proof_file_path")),
        "submitted_at": row.get("pymt_txn_created_at"),
        "reviewed_at": row.get("pymt_txn_reviewed_at"),
        "reject_reason": row.get("pymt_txn_reject_reason"),
        "review_state": row.get("pymt_txn_review_state") or "not_required",
        "credits_taken_back": int(row.get("pymt_txn_credits_reversed") or 0),
    }


def session_body(row: Dict[str, Any], balance: int) -> Dict[str, Any]:
    """A checkout as the student and the web pages see it (the contract's shape)."""
    return {
        "session_id": row["pymt_txn_gateway_session_id"],
        "status": row["pymt_txn_gateway_status"],
        "amount": float(row["pymt_txn_amount"] or 0),
        "credits": int(row["pymt_txn_credits"] or 0),
        "method": row.get("pymt_txn_gateway_method"),
        "created_at": row.get("pymt_txn_created_at"),
        "expires_at": row.get("pymt_txn_gateway_expires_at"),
        "paid_at": row.get("pymt_txn_gateway_paid_at"),
        "balance": balance,
        "return_to": row.get("pymt_txn_gateway_return_to") or "web",
    }


def _summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Money actually taken in: only purchases whose credits were added and kept. A pending, cancelled or expired checkout,
    or a receipt purchase that was rejected, added nothing, so it is not counted (it still shows in the status counts)."""
    rows = [r for r in rows if public_status(r["pymt_txn_status"]) == "approved"]
    return {"count": len(rows), "credits": sum(int(r["pymt_txn_credits"] or 0) for r in rows),
            "amount": round(sum(float(r["pymt_txn_amount"] or 0) for r in rows), 2)}


class PaymentService:

    @staticmethod
    def _client():
        return DatabasePersistenceService.get_client()

    @classmethod
    async def is_admin(cls, user_id: str) -> bool:
        client = cls._client()

        def _fetch():
            return client.table("admin_user").select("user_id").eq("user_id", user_id).execute().data

        try:
            return bool(await asyncio.to_thread(_fetch))
        except Exception as error:   # no admin table yet, or the database is unreachable: nobody is an admin
            logger.warning("Admin check failed: %s", error)
            return False

    # -----------------------------------------------------------------------------------------------------------------------
    # Checkout (the student's side)
    # -----------------------------------------------------------------------------------------------------------------------
    @classmethod
    async def _call(cls, name: str, params: Dict[str, Any]) -> Any:
        """A database function. Its refusals become clear answers; anything else is 'nothing was charged'."""
        client = cls._client()
        try:
            return await asyncio.to_thread(lambda: client.rpc(name, params).execute().data)
        except Exception as error:
            text = str(error)
            for code, (message, status) in REFUSALS.items():
                if code in text:
                    raise PaymentError(message, status)
            logger.error("%s failed: %s", name, error)
            raise PaymentError(UNAVAILABLE, 503)

    @classmethod
    async def _expire_due(cls) -> None:
        await cls._call("expire_gateway_checkouts", {"p_now": _now().isoformat()})

    @classmethod
    async def _find_session(cls, session_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        client = cls._client()

        def _fetch():
            query = client.table("pymt_txn").select(FIELDS).eq("pymt_txn_gateway_session_id", session_id)
            if user_id is not None:
                query = query.eq("user_id", user_id)
            return query.execute().data or []

        found = await asyncio.to_thread(_fetch)
        return found[0] if found else None

    @classmethod
    async def create_checkout(cls, user_id: str, credit_amount: int, return_to: str = "web") -> Dict[str, Any]:
        """A pending purchase with a session. Credits and amount come from the package list, never from the caller."""
        payment_gateway.ensure_configured()
        if credit_amount not in PACKAGES:
            raise PaymentError("Choose one of the credit packages.")
        amount = round(credit_amount * PACKAGES[credit_amount], 2)
        session_id = f"cs_sim_{uuid.uuid4().hex}"
        expires_at = _now() + timedelta(minutes=payment_gateway.checkout_expiry_minutes())
        await cls._call("create_gateway_checkout", {
            "p_user_id": user_id, "p_credits": credit_amount, "p_amount": amount, "p_session_id": session_id,
            "p_expires_at": expires_at.isoformat(), "p_return_to": return_to})
        return {"session_id": session_id, "checkout_url": f"/pay/{session_id}",
                "status": "pending", "amount": amount, "credits": credit_amount,
                "expires_at": expires_at.isoformat(), "return_to": return_to}

    @classmethod
    async def get_session(cls, user_id: str, session_id: str) -> Dict[str, Any]:
        await cls._expire_due()
        row = await cls._find_session(session_id, user_id)
        if row is None:
            raise PaymentError(NOT_FOUND, 404)
        return session_body(row, await credits_service.get_balance(user_id))

    @classmethod
    async def pay_session(cls, user_id: str, session_id: str, method: str) -> Dict[str, Any]:
        """Test mode only. Builds the payment event the gateway would send, signs it and runs it through the same
        verification and completion as the webhook."""
        payment_gateway.ensure_configured()
        if method not in GATEWAY_METHODS:
            raise PaymentError("Choose GCash, Maya or Card.")
        await cls._expire_due()
        row = await cls._find_session(session_id, user_id)
        if row is None:
            raise PaymentError(NOT_FOUND, 404)
        status = row["pymt_txn_gateway_status"]
        if status == "cancelled":
            raise PaymentError(CANCELLED, 409)
        if status == "expired":
            raise PaymentError(EXPIRED, 409)
        if status != "paid":
            event = {"id": f"evt_sim_{uuid.uuid4().hex}", "type": PAID_EVENT, "session_id": session_id,
                     "method": method, "amount": centavos(row["pymt_txn_amount"])}
            body = json.dumps(event, separators=(",", ":")).encode()
            await cls.handle_event(body, payment_gateway.sign_event(body, int(time.time())))
        row = await cls._find_session(session_id, user_id)
        return session_body(row, await credits_service.get_balance(user_id))

    @classmethod
    async def cancel_session(cls, user_id: str, session_id: str) -> Dict[str, Any]:
        await cls._expire_due()
        if await cls._find_session(session_id, user_id) is None:
            raise PaymentError(NOT_FOUND, 404)
        await cls._call("cancel_gateway_checkout", {"p_session_id": session_id, "p_user_id": user_id})
        row = await cls._find_session(session_id, user_id)
        return session_body(row, await credits_service.get_balance(user_id))

    # -----------------------------------------------------------------------------------------------------------------------
    # The webhook: the only way credits are added. Used by the webhook route and by the test-mode pay step.
    # -----------------------------------------------------------------------------------------------------------------------
    @classmethod
    async def handle_event(cls, body: bytes, header: Optional[str]) -> Dict[str, Any]:
        if not payment_gateway.verify_event(header, body):
            raise PaymentError(SIGNATURE_REFUSED, 401)
        try:
            event = json.loads(body)
        except ValueError:
            raise PaymentError("This is not a payment event.", 422)
        if not isinstance(event, dict) or event.get("type") != PAID_EVENT:
            return {"received": True, "processed": False, "credited": False}
        session_id = str(event.get("session_id") or "")
        row = await cls._find_session(session_id)
        if row is None:
            raise PaymentError(NOT_FOUND, 404)
        if event.get("amount") != centavos(row["pymt_txn_amount"]):
            raise PaymentError("The amount does not match this checkout.", 422)
        await cls._expire_due()
        result = await cls._call("complete_gateway_purchase", {
            "p_session_id": session_id, "p_event_id": str(event.get("id") or ""), "p_method": event.get("method")})
        return {"received": True, "processed": True, "credited": bool(result.get("credited")),
                "session_id": session_id}

    # -----------------------------------------------------------------------------------------------------------------------
    # The student's history and the admin's monitoring
    # -----------------------------------------------------------------------------------------------------------------------
    @classmethod
    async def list_for_user(cls, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        client = cls._client()

        def _fetch():
            return (client.table("pymt_txn").select(FIELDS).eq("user_id", user_id)
                    .order("pymt_txn_created_at", desc=True).limit(limit).execute().data or [])

        return [public_row(row) for row in await asyncio.to_thread(_fetch)]

    @classmethod
    async def _all_rows(cls) -> List[Dict[str, Any]]:
        """Every transaction, newest first. ponytail: read into memory for the totals and filters; move them to SQL once the table is large."""
        client = cls._client()

        def _fetch():
            return client.table("pymt_txn").select(FIELDS).order("pymt_txn_created_at", desc=True).execute().data or []

        return await asyncio.to_thread(_fetch)

    @classmethod
    async def overview(cls) -> Dict[str, Any]:
        """Totals of all transactions, all time and today (Philippine day), with counts by status, review state and gateway status."""
        rows = await cls._all_rows()
        today = datetime.now(PHILIPPINE_TIME).date()
        by_status = {name: 0 for name in STATUSES}
        by_review_state = {name: 0 for name in REVIEW_STATES}
        by_gateway_status = {name: 0 for name in GATEWAY_STATUSES}
        for row in rows:
            status = public_status(row["pymt_txn_status"])
            by_status[status] = by_status.get(status, 0) + 1
            state = row.get("pymt_txn_review_state") or "not_required"
            by_review_state[state] = by_review_state.get(state, 0) + 1
            if row.get("pymt_txn_gateway_status") in by_gateway_status:
                by_gateway_status[row["pymt_txn_gateway_status"]] += 1
        return {"philippine_date": today.isoformat(),
                "all_time": _summary(rows),
                "today": _summary([row for row in rows if philippine_day(row["pymt_txn_created_at"]) == today]),
                "by_status": by_status, "by_review_state": by_review_state, "by_gateway_status": by_gateway_status,
                "unreviewed_count": by_review_state["unreviewed"]}

    @classmethod
    async def list_for_admin(cls, status: str = "all", review_state: Optional[str] = None, date_from: Optional[date] = None,
                             date_to: Optional[date] = None, limit: int = 50, offset: int = 0,
                             gateway_status: Optional[str] = None, method: Optional[str] = None,
                             source: Optional[str] = None, q: Optional[str] = None) -> Dict[str, Any]:
        """Transactions matching the filters, one page at a time, with who sent them, who reviewed them and the audit trail."""
        rows = await cls._all_rows()
        search = (q or "").strip().lower()
        owners = (await cls._people_and_trail(rows))[0] if search else {}

        def found(row):
            person = owners.get(row["user_id"]) or {}
            shown = public_row(row)
            text = [person.get("user_first_name"), person.get("user_last_name"), person.get("user_email"), shown["reference"],
                    shown["reference_number"], shown["session_id"]]
            return search in " ".join(str(value) for value in text if value).lower()

        def matches(row):
            if status != "all" and public_status(row["pymt_txn_status"]) != status:
                return False
            if review_state and (row.get("pymt_txn_review_state") or "not_required") != review_state:
                return False
            if gateway_status and row.get("pymt_txn_gateway_status") != gateway_status:
                return False
            if method and str(public_row(row)["method"] or "").lower() != method:
                return False
            if source and public_row(row)["provider"] != ("simulated" if source == "checkout" else "receipt"):
                return False
            if search and not found(row):
                return False
            day = philippine_day(row["pymt_txn_created_at"])
            return (date_from is None or day >= date_from) and (date_to is None or day <= date_to)

        matched = [row for row in rows if matches(row)]
        page = matched[offset:offset + limit]
        people, trail = await cls._people_and_trail(page)

        def name(user_id):
            person = people.get(user_id) or {}
            return " ".join(filter(None, [person.get("user_first_name"), person.get("user_last_name")])) or "Unknown account"

        items = []
        for row in page:
            person = people.get(row["user_id"]) or {}
            items.append({**public_row(row), "user_name": name(row["user_id"]), "user_email": person.get("user_email"),
                          "reviewed_by": name(row["pymt_txn_reviewed_by"]) if row.get("pymt_txn_reviewed_by") else None,
                          "audit": [{"action": e["payment_audit_action"], "reason": e.get("payment_audit_reason"),
                                     "credits_taken_back": int(e.get("payment_audit_credits_reversed") or 0),
                                     "at": e["payment_audit_created_at"],
                                     "by": name(e["admin_id"]) if e.get("admin_id") else name(row["user_id"])}
                                    for e in trail if e["pymt_txn_id"] == row["pymt_txn_id"]]})
        unreviewed = sum(1 for row in rows if row.get("pymt_txn_review_state") == "unreviewed")
        return {"items": items, "total": len(matched), "limit": limit, "offset": offset, "pending_count": unreviewed}

    @classmethod
    async def _people_and_trail(cls, page: List[Dict[str, Any]]):
        if not page:
            return {}, []
        client = cls._client()
        ids = sorted({row["user_id"] for row in page} | {row["pymt_txn_reviewed_by"] for row in page if row.get("pymt_txn_reviewed_by")})
        txn_ids = [row["pymt_txn_id"] for row in page]

        def _fetch():
            people = (client.table("user").select("user_id, user_first_name, user_last_name, user_email")
                      .in_("user_id", ids).execute().data or [])
            trail = (client.table("payment_audit").select(
                "pymt_txn_id, admin_id, payment_audit_action, payment_audit_reason, payment_audit_credits_reversed, "
                "payment_audit_created_at, payment_audit_id")
                .in_("pymt_txn_id", txn_ids).order("payment_audit_id").execute().data or [])
            return people, trail

        people, trail = await asyncio.to_thread(_fetch)
        return {p["user_id"]: p for p in people}, trail

    @classmethod
    async def proof_file(cls, user_id: str, pymt_txn_id: str, admin: bool):
        """(bytes, content type) of an old receipt's proof: for the administrator, or for the person who sent it."""
        client = cls._client()

        def _fetch():
            query = client.table("pymt_txn").select("user_id, pymt_txn_proof_file_path").eq("pymt_txn_id", pymt_txn_id)
            if not admin:
                query = query.eq("user_id", user_id)
            found = query.execute().data
            path = found[0].get("pymt_txn_proof_file_path") if found else None
            if not path:
                raise PaymentError("There is no proof file for this payment.", 404)
            return client.storage.from_(PROOF_BUCKET).download(path), path

        data, path = await asyncio.to_thread(_fetch)
        kinds = {suffix: kind for kind, suffix in PROOF_TYPES.items()}
        return data, kinds.get(path.rsplit(".", 1)[-1], "application/octet-stream")


payment_service = PaymentService()
