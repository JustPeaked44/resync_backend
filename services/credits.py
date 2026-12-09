"""
Report-unlock credits ledger service.

Wallet changes use the Supabase RPCs in migrations/004_credits.sql and
migrations/009_scan_unlock.sql. The unlock RPC charges and marks the
stored report unlocked in one transaction.
"""

import logging
import os
from typing import Any, Dict, List, Optional

from services.db_service import DatabasePersistenceService

logger = logging.getLogger("resync.credits")

# Credits are real: a new account starts with whatever its wallet holds (nothing, after migration 015) and every
# unlock spends one. The only way to switch that off is an explicit testing flag; the old CREDITS_ENABLED=false setting
# that made every account show 999 credits is no longer read, so it cannot be left on by mistake.
CREDITS_ENABLED = os.getenv("CREDITS_UNLIMITED_FOR_TESTING", "false").strip().lower() not in ("true", "1", "yes")
UNLIMITED_BALANCE = 999


class InsufficientCreditsError(Exception):
    """Raised when a user has no scan credits left. Caught in main.py and
    translated to HTTP 402 Payment Required."""

    def __init__(self, user_id: str, balance: int = 0) -> None:
        self.user_id = user_id
        self.balance = balance
        super().__init__(f"User {user_id} has insufficient credits (balance={balance}).")


class CreditsService:

    @staticmethod
    def _client():
        return DatabasePersistenceService.get_client()

    @classmethod
    async def get_balance(cls, user_id: str) -> int:
        if not CREDITS_ENABLED:
            return UNLIMITED_BALANCE
        import asyncio
        client = cls._client()

        def _fetch():
            return client.rpc("get_credit_balance", {"p_user_id": user_id}).execute().data

        return await asyncio.to_thread(_fetch)

    @classmethod
    async def unlock_report(cls, user_id: str, analysis_run_id: str) -> Dict[str, Any]:
        """Run the database's atomic report unlock transaction."""
        import asyncio
        client = cls._client()

        def _call():
            return client.rpc("unlock_scan_report", {
                "p_user_id": user_id,
                "p_analysis_run_id": analysis_run_id,
                "p_charge": CREDITS_ENABLED,
            }).execute().data

        return await asyncio.to_thread(_call)

    @classmethod
    async def debit_scan_credit(cls, user_id: str, analysis_run_id: str) -> int:
        """Atomically debits one credit for a scan. Raises
        InsufficientCreditsError if the user's balance is 0."""
        if not CREDITS_ENABLED:
            return UNLIMITED_BALANCE
        import asyncio
        client = cls._client()
        idempotency_key = f"scan_debit:{analysis_run_id}"

        def _call():
            return client.rpc("debit_scan_credit", {
                "p_user_id": user_id,
                "p_analysis_run_id": analysis_run_id,
                "p_idempotency_key": idempotency_key,
            }).execute()

        try:
            resp = await asyncio.to_thread(_call)
            return resp.data
        except Exception as exc:
            if "INSUFFICIENT_CREDITS" in str(exc):
                balance = await cls.get_balance(user_id)
                raise InsufficientCreditsError(user_id, balance) from exc
            raise

    @classmethod
    async def refund_scan_credit(cls, user_id: str, analysis_run_id: str) -> Optional[int]:
        """Refunds the credit for a scan that failed after being debited.
        A failed scan must never cost the student a credit. Never raises --
        a refund failure is logged, not surfaced, since the scan failure
        itself is already the thing the caller needs to report."""
        if not CREDITS_ENABLED:
            return None
        import asyncio
        client = cls._client()
        idempotency_key = f"scan_debit:{analysis_run_id}"

        def _call():
            return client.rpc("refund_scan_credit", {
                "p_user_id": user_id,
                "p_analysis_run_id": analysis_run_id,
                "p_idempotency_key": f"refund:{idempotency_key}",
            }).execute()

        try:
            resp = await asyncio.to_thread(_call)
            return resp.data
        except Exception as exc:
            logger.error("Failed to refund credit for user %s, run %s: %s", user_id, analysis_run_id, exc)
            return None

    @classmethod
    async def get_ledger_history(cls, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        import asyncio
        client = cls._client()

        def _fetch():
            resp = (
                client.table("credit_ledger")
                .select("credit_ledger_id, credit_ledger_kind, credit_ledger_delta, credit_ledger_balance_after, analysis_run_id, credit_ledger_note, credit_ledger_created_at")
                .eq("user_id", user_id)
                .order("credit_ledger_created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return [{"ledger_id": row["credit_ledger_id"], "kind": row["credit_ledger_kind"],
                     "delta": row["credit_ledger_delta"], "balance_after": row["credit_ledger_balance_after"],
                     "analysis_run_id": row.get("analysis_run_id"), "note": row.get("credit_ledger_note"),
                     "created_at": row["credit_ledger_created_at"]} for row in (resp.data or [])]

        return await asyncio.to_thread(_fetch)


credits_service = CreditsService()
