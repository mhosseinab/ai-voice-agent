"""Small scoped credentials for the single-operator pilot.

Tokens travel in WebSocket subprotocols or HttpOnly cookies, never URLs. The
server does not store raw operator/session tokens in SQLite or log messages.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlsplit

from .config import Settings


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode(raw: str) -> bytes:
    if not raw or len(raw) > 4096 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for c in raw):
        raise ValueError("Invalid token encoding")
    decoded = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
    if _encode(decoded) != raw:
        raise ValueError("Noncanonical token encoding")
    return decoded


def issue_credential(settings: Settings, session_id: str, scope: str = "session") -> str:
    if not isinstance(session_id, str) or not session_id or len(session_id) > 128:
        raise ValueError("Invalid session identifier")
    if scope not in {"session", "operator", "telephony"}:
        raise ValueError("Unknown credential scope")
    now = int(time.time())
    payload = _encode(json.dumps({
        "v": 1, "sid": session_id, "scope": scope, "iat": now,
        "exp": now + settings.credential_ttl_seconds, "nonce": secrets.token_urlsafe(12),
    }, separators=(",", ":"), sort_keys=True).encode())
    signature = _encode(hmac.new(settings.session_secret.encode(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{signature}"


def verify_credential(settings: Settings, token: str, session_id: str | None = None, scope: str = "session") -> bool:
    if not isinstance(token, str) or len(token) > 4096 or scope not in {"session", "operator", "telephony"}:
        return False
    try:
        payload, signature = token.split(".")
        expected = hmac.new(settings.session_secret.encode(), payload.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _decode(signature)):
            return False
        claims = json.loads(_decode(payload))
        if not isinstance(claims, dict) or claims.get("v") != 1 or claims.get("scope") != scope:
            return False
        now = int(time.time())
        issued, expires = claims.get("iat"), claims.get("exp")
        if type(issued) is not int or type(expires) is not int or not issued <= now < expires:
            return False
        if expires - issued > settings.credential_ttl_seconds or expires <= issued:
            return False
        sid = claims.get("sid")
        if not isinstance(sid, str) or not sid or len(sid) > 128:
            return False
        if session_id is not None and not hmac.compare_digest(sid.encode(), session_id.encode()):
            return False
        return isinstance(claims.get("nonce"), str) and len(claims["nonce"]) >= 12
    except (ValueError, TypeError, UnicodeError, KeyError):
        return False


def _normalized_origin(origin: str) -> tuple[str, str, int] | None:
    try:
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment or "\\" in origin
        ):
            return None
        return parsed.scheme, parsed.hostname.lower(), parsed.port or (443 if parsed.scheme == "https" else 80)
    except (ValueError, AttributeError):
        return None


def valid_origin(settings: Settings, origin: str | None) -> bool:
    """Missing, opaque, wildcard, suffix-match and credentialed origins fail."""
    if not isinstance(origin, str) or not origin:
        return False
    normalized = _normalized_origin(origin)
    return normalized is not None and any(normalized == _normalized_origin(allowed) for allowed in settings.allowed_origins)


def verify_operator(settings: Settings, token: str | None) -> bool:
    if not settings.operator_token or not isinstance(token, str) or not token or len(token) > 4096:
        return False
    return hmac.compare_digest(
        hashlib.sha256(settings.operator_token.encode()).digest(),
        hashlib.sha256(token.encode()).digest(),
    )
