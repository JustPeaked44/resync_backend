"""The proof of payment that travels with a purchase: what is accepted, before anything is stored."""

import base64

import pytest

import main
from services.db_service import DatabasePersistenceService
from services.payments import PaymentError, decode_proof

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nhello").decode()
JPEG = base64.b64encode(b"\xff\xd8\xff\xe0hello").decode()
WEBP = base64.b64encode(b"RIFF\x00\x00\x00\x00WEBPhello").decode()
PDF = base64.b64encode(b"%PDF-1.7 hello").decode()


def proof(**changes):
    values = dict(reference_number="1234 567 890", payer_name="Synthetic Tester", file_name="receipt.png",
                  content_type="image/png", proof_data=PNG)
    return main.PurchaseProof(**{**values, **changes})


def test_pictures_and_pdfs_that_are_really_that_type_are_accepted():
    for content_type, data in (("image/png", PNG), ("image/jpeg", JPEG), ("image/webp", WEBP), ("application/pdf", PDF)):
        assert decode_proof(content_type, data)


@pytest.mark.parametrize("content_type,data,status", [
    ("application/zip", PNG, 422),                                          # not an allowed type
    ("image/png", base64.b64encode(b"MZ a program").decode(), 422),         # claims to be a PNG, is not
    ("application/pdf", PNG, 422),
    ("image/png", "not-base64!", 422),
    ("image/png", "A" * (3 * 1024 * 1024), 413),                            # over 2 MB
])
def test_anything_else_is_refused(content_type, data, status):
    with pytest.raises(PaymentError) as error:
        decode_proof(content_type, data)
    assert error.value.status == status


def test_proof_client_requires_service_role(monkeypatch):
    monkeypatch.setattr(DatabasePersistenceService, "_client", None)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon-only")
    with pytest.raises(ValueError, match="SUPABASE_SERVICE_ROLE_KEY"):
        DatabasePersistenceService.get_client()


def test_a_reference_number_with_odd_characters_is_refused():
    with pytest.raises(Exception):
        proof(reference_number="<script>")
    with pytest.raises(Exception):
        proof(reference_number="12")
    with pytest.raises(Exception):
        main.PurchaseRequest(credit_amount=5, method="paypal")
