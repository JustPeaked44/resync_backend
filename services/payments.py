"""Credit purchases (migrations/019_payment_verification.sql, 020_instant_credits.sql).

A purchase adds its credits at once: submit_instant_purchase records the purchase and its proof and adds the credits in one
database call, so a student never waits for an administrator. Afterwards an administrator reviews it: confirm (no credits
change) or reject (the unused credits of that purchase are taken back)."""
import asyncio
import base64
import binascii
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from services.credits import CREDITS_ENABLED, UNLIMITED_BALANCE, credits_service
from services.db_service import DatabasePersistenceService

logger = logging.getLogger("resync.payments")

PHILIPPINE_TIME = timezone(timedelta(hours=8))   # the day boundary for "today" and date filters
PACKAGES = {1: 25.0, 5: 25.0, 20: 22.5, 50: 20.0}   # credits -> price per credit (PHP); the server decides the price
METHODS = ("gcash", "bank_transfer")   # the only ways to pay: each comes with a receipt that an administrator reviews
PROOF_METHODS = METHODS
CARD_REFUSED = "Card payments are not available. Pay by GCash or bank transfer and attach the receipt."
PROOF_BUCKET = "payment-proofs"
PROOF_MAX_BYTES = 2 * 1024 * 1024
PROOF_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "application/pdf": "pdf"}
STATUSES = ("pending", "approved", "rejected", "failed")    # as the app names them; the database's 'paid' is 'approved'
REVIEW_STATES = ("unreviewed", "confirmed", "rejected", "not_required")
FIELDS = ("pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount, pymt_txn_provider, pymt_txn_created_at, "
          "pymt_txn_proof_reference, pymt_txn_proof_payer_name, pymt_txn_proof_file_path, pymt_txn_reviewed_at, "
          "pymt_txn_reviewed_by, pymt_txn_reject_reason, pymt_txn_review_state, pymt_txn_credits_reversed")
NOT_READY = "Purchases are not set up on the server yet (migration 020). No payment was recorded."
FAILED = "Your payment was recorded as failed and no credits were added. Please try again."


class PaymentError(Exception):
    """A refusal the person can act on; `status` is the HTTP code main.py answers with."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


DECISION_ERRORS = {
    "NOT_ADMIN": ("Only an administrator can do this.", 403),
    "OWN_PAYMENT": ("You cannot review your own payment.", 403),
    "PAYMENT_NOT_FOUND": ("This payment was not found.", 404),
    "ALREADY_DECIDED": ("This payment was already rejected. Its credits were already taken back.", 409),
    "NOT_REVIEWABLE": ("This payment has nothing to review. No credits were added for it.", 409),
    "REASON_REQUIRED": ("Give a reason of 3 to 500 characters.", 422),
}


def reference_key(reference: str) -> str:
    """The reference number as the database compares it: spaces and dashes removed, upper case."""
    return re.sub(r"[\s-]", "", reference).upper()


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


def decode_proof(content_type: str, data: str) -> bytes:
    """The proof's bytes, checked: an allowed type, at most 2 MB, and a file that really is that type."""
    if content_type not in PROOF_TYPES:
        raise PaymentError("Upload a PNG, JPEG, WebP or PDF file.", 422)
    if len(data.rstrip("=")) * 3 // 4 > PROOF_MAX_BYTES:
        raise PaymentError("The proof of payment is larger than 2 MB.", 413)
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise PaymentError("The proof of payment is not valid base64.", 422)
    real = ((content_type == "image/png" and raw.startswith(b"\x89PNG\r\n\x1a\n"))
            or (content_type == "image/jpeg" and raw.startswith(b"\xff\xd8\xff"))
            or (content_type == "image/webp" and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
            or (content_type == "application/pdf" and raw.startswith(b"%PDF-")))
    if not real:
        raise PaymentError("That file is not a readable picture or PDF of a receipt.", 422)
    return raw


def public_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """A purchase as the app shows it. The storage path stays on the server."""
    return {
        "pymt_txn_id": row["pymt_txn_id"],
        "reference": f"RS-{str(row['pymt_txn_id'])[:8].upper()}",
        "status": public_status(row["pymt_txn_status"]),
        "credit_amount": row["pymt_txn_credits"],
        "amount": float(row["pymt_txn_amount"] or 0),
        "method": row["pymt_txn_provider"],
        "reference_number": row.get("pymt_txn_proof_reference"),
        "payer_name": row.get("pymt_txn_proof_payer_name"),
        "has_proof": bool(row.get("pymt_txn_proof_file_path")),
        "submitted_at": row.get("pymt_txn_created_at"),
        "reviewed_at": row.get("pymt_txn_reviewed_at"),
        "reject_reason": row.get("pymt_txn_reject_reason"),
        "review_state": row.get("pymt_txn_review_state") or "not_required",
        "credits_taken_back": int(row.get("pymt_txn_credits_reversed") or 0),
    }


def _summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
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

    @classmethod
    async def submit(cls, user_id: str, credit_amount: int, method: str,
                     proof: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Records the purchase with its proof and adds its credits, in one database call."""
        if credit_amount not in PACKAGES:
            raise PaymentError("Choose one of the credit packages.")
        if method == "card":
            raise PaymentError(CARD_REFUSED, 422)
        if method not in METHODS:
            raise PaymentError("Unknown payment method.", 422)
        if method in PROOF_METHODS and not proof:
            raise PaymentError("Attach the proof of payment: a screenshot or PDF of the receipt.")
        raw = decode_proof(proof["content_type"], proof["proof_data"]) if method in PROOF_METHODS else None
        if raw is not None and len(reference_key(proof["reference_number"])) < 4:
            raise PaymentError("Enter the reference number from the receipt.")
        client = cls._client()
        txn_id = str(uuid.uuid4())
        amount = round(credit_amount * PACKAGES[credit_amount], 2)
        path = f"{user_id}/{txn_id}/{uuid.uuid4()}.{PROOF_TYPES[proof['content_type']]}" if raw is not None else None
        params = {"p_user_id": user_id, "p_pymt_txn_id": txn_id, "p_credits": credit_amount, "p_amount": amount,
                  "p_provider": method, "p_proof_method": method if raw is not None else None,
                  "p_reference": proof["reference_number"].strip() if raw is not None else None,
                  "p_payer_name": proof.get("payer_name") if raw is not None else None, "p_file_path": path}

        def _save():
            if path:
                client.storage.from_(PROOF_BUCKET).upload(path, raw, {"content-type": proof["content_type"]})
            try:
                return client.rpc("submit_instant_purchase", params).execute().data
            except Exception:
                if path:   # the purchase was not recorded, so its file belongs to nothing
                    try:
                        client.storage.from_(PROOF_BUCKET).remove([path])
                    except Exception as error:
                        logger.warning("Could not remove an unused proof file: %s", error)
                raise

        try:
            result = await asyncio.to_thread(_save)
        except PaymentError:
            raise
        except Exception as error:
            text = str(error)
            if "PAYMENT_METHOD_NOT_ALLOWED" in text:
                raise PaymentError(CARD_REFUSED, 422)
            if "PROOF_REQUIRED" in text:
                raise PaymentError("Attach the proof of payment: a screenshot or PDF of the receipt.", 422)
            if "pymt_txn_reference_once" in text:
                raise PaymentError("This reference number was already used for another payment.", 409)
            if "submit_instant_purchase" in text or "PGRST202" in text or "pymt_txn_review_state" in text:
                logger.error("Migration 020 is not applied: %s", error)
                raise PaymentError(NOT_READY, 503)
            logger.error("Could not record a payment for %s: %s", user_id, error)
            raise PaymentError("We could not record your payment. Nothing was charged. Please try again.", 503)
        if result.get("status") != "paid":
            logger.error("Credits could not be added for payment %s: %s", txn_id, result.get("error"))
            raise PaymentError(FAILED, 503)
        balance = result["balance"] if CREDITS_ENABLED else UNLIMITED_BALANCE
        return {"pymt_txn_id": txn_id, "checkout_reference": f"RS-{txn_id[:8].upper()}", "amount": amount,
                "credit_amount": credit_amount, "balance": balance, "method": method, "status": "approved",
                "review_state": "unreviewed"}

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
        """Totals of all transactions, all time and today (Philippine day), with counts by status and by review state."""
        rows = await cls._all_rows()
        today = datetime.now(PHILIPPINE_TIME).date()
        by_status = {name: 0 for name in STATUSES}
        by_review_state = {name: 0 for name in REVIEW_STATES}
        for row in rows:
            status = public_status(row["pymt_txn_status"])
            by_status[status] = by_status.get(status, 0) + 1
            state = row.get("pymt_txn_review_state") or "not_required"
            by_review_state[state] = by_review_state.get(state, 0) + 1
        return {"philippine_date": today.isoformat(),
                "all_time": _summary(rows),
                "today": _summary([row for row in rows if philippine_day(row["pymt_txn_created_at"]) == today]),
                "by_status": by_status, "by_review_state": by_review_state,
                "unreviewed_count": by_review_state["unreviewed"]}

    @classmethod
    async def list_for_admin(cls, status: str = "all", review_state: Optional[str] = None, date_from: Optional[date] = None,
                             date_to: Optional[date] = None, limit: int = 50, offset: int = 0) -> Dict[str, Any]:
        """Transactions matching the filters, one page at a time, with who sent them, who reviewed them and the audit trail."""
        rows = await cls._all_rows()

        def matches(row):
            if status != "all" and public_status(row["pymt_txn_status"]) != status:
                return False
            if review_state and (row.get("pymt_txn_review_state") or "not_required") != review_state:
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
        """(bytes, content type) of a purchase's proof: for the administrator, or for the person who sent it."""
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

    @classmethod
    async def confirm(cls, admin_id: str, pymt_txn_id: str) -> Dict[str, Any]:
        return await cls._decide("confirm_payment", {"p_admin_id": admin_id, "p_pymt_txn_id": pymt_txn_id}, admin_id, pymt_txn_id)

    @classmethod
    async def reject(cls, admin_id: str, pymt_txn_id: str, reason: str) -> Dict[str, Any]:
        return await cls._decide("reject_payment", {"p_admin_id": admin_id, "p_pymt_txn_id": pymt_txn_id, "p_reason": reason},
                                 admin_id, pymt_txn_id)

    @classmethod
    async def _decide(cls, function: str, params: Dict[str, Any], admin_id: str, pymt_txn_id: str) -> Dict[str, Any]:
        client = cls._client()

        try:
            result = await asyncio.to_thread(lambda: client.rpc(function, params).execute().data)
        except Exception as error:
            for code, (message, status) in DECISION_ERRORS.items():
                if code in str(error):
                    raise PaymentError(message, status)
            logger.error("%s on payment %s failed: %s", function, pymt_txn_id, error)
            raise PaymentError("The review could not be saved. Nothing changed. Please try again.", 503)
        logger.info("%s on payment %s by admin %s", function, pymt_txn_id, admin_id)
        return {**result, "status": public_status(result.get("status"))}


payment_service = PaymentService()
