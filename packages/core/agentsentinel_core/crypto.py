"""Password hashing, secret hashing, agent JWT signing (Ed25519)."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .settings import get_settings

_ph = PasswordHasher()


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, h: str) -> bool:
    try:
        return _ph.verify(h, pw)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def hash_token(token: str) -> str:
    """Keyed hash for high-entropy tokens (agent secrets, session tokens). Constant-time compare on verify."""
    key = get_settings().agent_secret_pepper.encode()
    return hmac.new(key, token.encode(), hashlib.sha256).hexdigest()


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a, b)


def new_token(prefix: str, nbytes: int = 32) -> str:
    return f"{prefix}_{secrets.token_urlsafe(nbytes)}"


@lru_cache
def _private_key() -> Ed25519PrivateKey:
    path = Path(get_settings().jwt_private_key_path)
    if path.exists():
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        assert isinstance(key, Ed25519PrivateKey)
        return key
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    return key


def key_id() -> str:
    pub = _private_key().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return hashlib.sha256(pub).hexdigest()[:16]


def jwks() -> dict[str, Any]:
    import base64

    pub = _private_key().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    x = base64.urlsafe_b64encode(pub).rstrip(b"=").decode()
    return {"keys": [{"kty": "OKP", "crv": "Ed25519", "alg": "EdDSA", "use": "sig", "kid": key_id(), "x": x}]}


def issue_agent_token(*, tenant_id: uuid.UUID, agent_id: uuid.UUID, credential_id: uuid.UUID,
                      environment: str, ttl_s: int | None = None) -> tuple[str, int]:
    ttl = ttl_s or get_settings().agent_token_ttl_s
    now = int(time.time())
    claims = {
        "iss": "agentsentinel", "aud": "agentsentinel-gateway", "sub": str(agent_id),
        "tid": str(tenant_id), "cid": str(credential_id), "env": environment,
        "iat": now, "nbf": now - 5, "exp": now + ttl, "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(claims, _private_key(), algorithm="EdDSA", headers={"kid": key_id()})
    return token, ttl


def verify_agent_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, _private_key().public_key(), algorithms=["EdDSA"], audience="agentsentinel-gateway",
                      issuer="agentsentinel", options={"require": ["exp", "sub", "tid", "cid"]})


def gateway_signature(body: bytes, ts: str, claims_header: str) -> str:
    key = get_settings().gateway_hmac_key.encode()
    msg = ts.encode() + b"." + claims_header.encode() + b"." + body
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def webhook_signature(body: bytes, ts: str, secret: str | None = None) -> str:
    key = (secret or get_settings().webhook_secret).encode()
    return hmac.new(key, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
