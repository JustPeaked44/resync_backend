"""Credit purchases that wait for an administrator (migrations/019_payment_verification.sql).

A purchase only records a request with its proof. Credits are added by the database function approve_payment, which only an
administrator in public.admin_user can trigger through this server, and which credits a request exactly once."""
import asyncio
import base64
import binascii
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from services.credits import CREDITS_ENABLED, UNLIMITED_BALANCE, credits_service
from services.db_service import DatabasePersistenceService

logger = logging.getLogger("resync.payments")

PACKAGES = {1: 25.0, 5: 25.0, 20: 22.5, 50: 20.0}   # credits -> price per credit (PHP); the server decides the price
METHODS = ("card", "gcash", "bank_transfer")
PROOF_METHODS = ("gcash", "bank_transfer")
PROOF_BUCKET = "payment-proofs"
PROOF_MAX_BYTES = 2 * 1024 * 1024
PROOF_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "application/pdf": "pdf"}
MAX_PENDING_PER_USER = 5
STATUSES = ("pending", "paid", "rejected")
FIELDS = ("pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount, pymt_txn_provider, pymt_txn_created_at, "
          "pymt_txn_proof_reference, pymt_txn_proof_payer_name, pymt_txn_proof_file_path, pymt_txn_reviewed_at, "
          "pymt_txn_reviewed_by, pymt_txn_reject_reason")
NOT_READY = "Payment verification is not set up on the server yet. No payment was recorded."


class PaymentError(Exception):
    """A refusal the person can act on; `status` is the HTTP code main.py answers with."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


DECISION_ERRORS = {
    "NOT_ADMIN": ("Only an administrator can do this.", 403),
    "OWN_PAYMENT": ("You cannot verify your own payment.", 403),
    "PAYMENT_NOT_FOUND": ("This payment request was not found.", 404),
    "ALREADY_DECIDED": ("This payment was already decided.", 409),
    "REASON_REQUIRED": ("Give a reason of 3 to 300 characters.", 422),
}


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
    """A payment request as the app shows it. The storage path stays on the server."""
    status = row["pymt_txn_status"]
    return {
        "pymt_txn_id": row["pymt_txn_id"],
        "reference": f"RS-{str(row['pymt_txn_id'])[:8].upper()}",
        "status": "approved" if status == "paid" else status,
        "credit_amount": row["pymt_txn_credits"],
        "amount": float(row["pymt_txn_amount"] or 0),
        "method": row["pymt_txn_provider"],
        "reference_number": row.get("pymt_txn_proof_reference"),
        "payer_name": row.get("pymt_txn_proof_payer_name"),
        "has_proof": bool(row.get("pymt_txn_proof_file_path")),
        "submitted_at": row.get("pymt_txn_created_at"),
        "reviewed_at": row.get("pymt_txn_reviewed_at"),
        "reject_reason": row.get("pymt_txn_reject_reason"),
    }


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
        """Records a payment waiting for verification. Adds no credits."""
        if credit_amount not in PACKAGES:
            raise PaymentError("Choose one of the credit packages.")
        if method not in METHODS:
            raise PaymentError("Unknown payment method.")
        if method in PROOF_METHODS and not proof:
            raise PaymentError("Attach the proof of payment: a screenshot or PDF of the receipt.")
        raw = decode_proof(proof["content_type"], proof["proof_data"]) if method in PROOF_METHODS else None
        client = cls._client()
        txn_id = str(uuid.uuid4())
        amount = round(credit_amount * PACKAGES[credit_amount], 2)
        row = {"pymt_txn_id": txn_id, "user_id": user_id, "pymt_txn_status": "pending", "pymt_txn_credits": credit_amount,
               "pymt_txn_amount": amount, "pymt_txn_provider": method, "pymt_txn_needs_review": True,
               "pymt_txn_created_at": datetime.now(timezone.utc).isoformat()}
        path = None
        if raw is not None:
            path = f"{user_id}/{txn_id}/{uuid.uuid4()}.{PROOF_TYPES[proof['content_type']]}"
            row.update({"pymt_txn_proof_method": method, "pymt_txn_proof_reference": proof["reference_number"].strip(),
                        "pymt_txn_proof_payer_name": proof.get("payer_name"), "pymt_txn_proof_file_path": path,
                        "pymt_txn_proof_uploaded_at": row["pymt_txn_created_at"]})

        def _save():
            waiting = (client.table("pymt_txn").select("pymt_txn_id").eq("user_id", user_id)
                       .eq("pymt_txn_needs_review", True).eq("pymt_txn_status", "pending").execute().data or [])
            if len(waiting) >= MAX_PENDING_PER_USER:
                raise PaymentError(f"You have {len(waiting)} payments waiting for verification. Please wait for them first.", 429)
            if path:
                client.storage.from_(PROOF_BUCKET).upload(path, raw, {"content-type": proof["content_type"]})
            try:
                client.table("pymt_txn").insert(row).execute()
            except Exception:
                if path:   # the request was not recorded, so its file belongs to nothing
                    try:
                        client.storage.from_(PROOF_BUCKET).remove([path])
                    except Exception as error:
                        logger.warning("Could not remove an unused proof file: %s", error)
                raise

        try:
            await asyncio.to_thread(_save)
        except PaymentError:
            raise
        except Exception as error:
            text = str(error)
            if "pymt_txn_reference_once" in text:
                raise PaymentError("This reference number was already used for a payment that is waiting or approved.", 409)
            if "pymt_txn_one_pending_card" in text:
                raise PaymentError("A card payment for this package is already waiting for verification.", 409)
            if "pymt_txn_needs_review" in text or "PGRST204" in text:
                logger.error("Migration 019 is not applied: %s", error)
                raise PaymentError(NOT_READY, 503)
            logger.error("Could not record a payment for %s: %s", user_id, error)
            raise PaymentError("We could not record your payment. Nothing was charged. Please try again.", 503)
        balance = UNLIMITED_BALANCE if not CREDITS_ENABLED else await credits_service.get_balance(user_id)
        return {"pymt_txn_id": txn_id, "checkout_reference": f"RS-{txn_id[:8].upper()}", "amount": amount,
                "credit_amount": credit_amount, "balance": balance, "method": method, "status": "pending"}

    @classmethod
    async def list_for_user(cls, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        client = cls._client()

        def _fetch():
            return (client.table("pymt_txn").select(FIELDS).eq("user_id", user_id).eq("pymt_txn_needs_review", True)
                    .order("pymt_txn_created_at", desc=True).limit(limit).execute().data or [])

        return [public_row(row) for row in await asyncio.to_thread(_fetch)]

    @classmethod
    async def list_for_admin(cls, status: str = "pending", limit: int = 100) -> Dict[str, Any]:
        """Requests with who sent them and their audit trail, plus how many are waiting."""
        client = cls._client()
        wanted = {"approved": "paid"}.get(status, status)

        def _fetch():
            query = client.table("pymt_txn").select(FIELDS).eq("pymt_txn_needs_review", True)
            if wanted in STATUSES:
                query = query.eq("pymt_txn_status", wanted)
            rows = query.order("pymt_txn_created_at", desc=wanted != "pending").limit(limit).execute().data or []
            waiting = (client.table("pymt_txn").select("pymt_txn_id").eq("pymt_txn_needs_review", True)
                       .eq("pymt_txn_status", "pending").execute().data or [])
            ids = sorted({row["user_id"] for row in rows} | {row["pymt_txn_reviewed_by"] for row in rows if row.get("pymt_txn_reviewed_by")})
            people = (client.table("user").select("user_id, user_first_name, user_last_name, user_email")
                      .in_("user_id", ids).execute().data or []) if ids else []
            trail = (client.table("payment_audit").select(
                "pymt_txn_id, admin_id, payment_audit_action, payment_audit_reason, payment_audit_created_at, payment_audit_id")
                .in_("pymt_txn_id", [row["pymt_txn_id"] for row in rows]).order("payment_audit_id").execute().data or []) if rows else []
            return rows, len(waiting), {p["user_id"]: p for p in people}, trail

        rows, waiting, people, trail = await asyncio.to_thread(_fetch)

        def name(user_id):
            person = people.get(user_id) or {}
            return " ".join(filter(None, [person.get("user_first_name"), person.get("user_last_name")])) or "Unknown account"

        items = []
        for row in rows:
            person = people.get(row["user_id"]) or {}
            items.append({**public_row(row), "user_name": name(row["user_id"]), "user_email": person.get("user_email"),
                          "reviewed_by": name(row["pymt_txn_reviewed_by"]) if row.get("pymt_txn_reviewed_by") else None,
                          "audit": [{"action": e["payment_audit_action"], "reason": e.get("payment_audit_reason"),
                                     "at": e["payment_audit_created_at"],
                                     "by": name(e["admin_id"]) if e.get("admin_id") else name(row["user_id"])}
                                    for e in trail if e["pymt_txn_id"] == row["pymt_txn_id"]]})
        return {"items": items, "pending_count": waiting}

    @classmethod
    async def proof_file(cls, user_id: str, pymt_txn_id: str, admin: bool):
        """(bytes, content type) of a request's proof: for the administrator, or for the person who sent it."""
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
    async def decide(cls, admin_id: str, pymt_txn_id: str, approve: bool, reason: str = "") -> Dict[str, Any]:
        client = cls._client()

        def _call():
            if approve:
                return client.rpc("approve_payment", {"p_admin_id": admin_id, "p_pymt_txn_id": pymt_txn_id}).execute().data
            return client.rpc("reject_payment", {"p_admin_id": admin_id, "p_pymt_txn_id": pymt_txn_id,
                                                 "p_reason": reason}).execute().data

        try:
            result = await asyncio.to_thread(_call)
        except Exception as error:
            for code, (message, status) in DECISION_ERRORS.items():
                if code in str(error):
                    raise PaymentError(message, status)
            logger.error("Decision on payment %s failed: %s", pymt_txn_id, error)
            raise PaymentError("The decision could not be saved. Nothing changed. Please try again.", 503)
        logger.info("Payment %s %s by admin %s", pymt_txn_id, "approved" if approve else "rejected", admin_id)
        return {**result, "status": "approved" if result.get("status") == "paid" else result.get("status")}


payment_service = PaymentService()
