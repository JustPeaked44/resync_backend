"""The database client for payments needs the service role key. (The receipt upload it used to serve is retired: see
test_payment_api.py.)"""

import pytest

from services.db_service import DatabasePersistenceService


def test_proof_client_requires_service_role(monkeypatch):
    monkeypatch.setattr(DatabasePersistenceService, "_client", None)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon-only")
    with pytest.raises(ValueError, match="SUPABASE_SERVICE_ROLE_KEY"):
        DatabasePersistenceService.get_client()
