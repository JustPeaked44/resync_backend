"""The payment gateway seam for credit purchases (see migrations/021_simulated_gateway.sql).

Only the simulated provider exists: test mode, no money moves. A real provider would be added here (a new value of
PAYMENT_PROVIDER and its own sign/verify), not in the routes.

Events are signed with HMAC-SHA256 over "<unix time>.<raw body>" using SIMULATED_GATEWAY_SECRET. The header has the shape of
PayMongo's signature header: "t=<unix time>,te=<hex signature>". Verification refuses a timestamp more than 300 seconds away
and compares signatures in constant time."""
import hashlib
import hmac
import os
import time
from typing import Optional

PROVIDER = "simulated"
SIGNATURE_HEADER = "Simulated-Signature"
SIGNATURE_TOLERANCE_SECONDS = 300
DEFAULT_EXPIRY_MINUTES = 30
NOT_CONFIGURED = "Test payments are not set up on this server."


class GatewayUnavailable(Exception):
    """The gateway cannot be used here: another provider is set, or the secret is missing. Answered with 503."""


def provider() -> str:
    return os.getenv("PAYMENT_PROVIDER", PROVIDER).strip().lower() or PROVIDER


def checkout_expiry_minutes() -> int:
    try:
        minutes = int(os.getenv("CHECKOUT_EXPIRY_MINUTES", str(DEFAULT_EXPIRY_MINUTES)))
    except ValueError:
        return DEFAULT_EXPIRY_MINUTES
    return minutes if minutes > 0 else DEFAULT_EXPIRY_MINUTES


def ensure_configured() -> str:
    """Returns the signing secret, or raises GatewayUnavailable when the simulated gateway may not be used."""
    if provider() != PROVIDER:
        raise GatewayUnavailable(NOT_CONFIGURED)
    secret = os.getenv("SIMULATED_GATEWAY_SECRET", "").strip()
    if not secret:
        raise GatewayUnavailable(NOT_CONFIGURED)
    return secret


def _mac(secret: str, timestamp: int, body: bytes) -> str:
    return hmac.new(secret.encode(), str(timestamp).encode() + b"." + body, hashlib.sha256).hexdigest()


def sign_event(body: bytes, timestamp: int) -> str:
    return f"t={timestamp},te={_mac(ensure_configured(), timestamp, body)}"


def verify_event(header: Optional[str], body: bytes, now: Optional[float] = None) -> bool:
    secret = ensure_configured()
    if not header:
        return False
    parts = dict(item.strip().split("=", 1) for item in header.split(",") if "=" in item)
    timestamp, given = parts.get("t", ""), parts.get("te", "")
    if not timestamp.isdigit() or not given:
        return False
    current = time.time() if now is None else now
    if abs(current - int(timestamp)) > SIGNATURE_TOLERANCE_SECONDS:
        return False
    return hmac.compare_digest(_mac(secret, int(timestamp), body).encode(), given.encode())
