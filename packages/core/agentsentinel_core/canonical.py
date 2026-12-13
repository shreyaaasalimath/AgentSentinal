"""Deterministic serialization and hashing.

Canonical JSON: UTF-8, keys sorted, no insignificant whitespace, no NaN/Infinity, floats rejected
(money and every hashed value must be integers, strings, booleans, null, lists or objects). This gives
stable payload digests across Python, Go and TypeScript implementations (see packages/contracts/CANONICAL.md).
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID


class CanonicalizationError(ValueError):
    pass


def _normalize(value: Any) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        raise CanonicalizationError("floats are not allowed in canonical payloads (use integer minor units)")
    if isinstance(value, Decimal):
        raise CanonicalizationError("decimals must be converted to integer minor units before hashing")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise CanonicalizationError("object keys must be strings")
            out[k] = _normalize(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    if hasattr(value, "model_dump"):
        return _normalize(value.model_dump(mode="python"))
    raise CanonicalizationError(f"unsupported type {type(value).__name__}")


def canonical_json(value: Any) -> str:
    return json.dumps(_normalize(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def digest(value: Any) -> str:
    """sha256 over canonical JSON, prefixed with algorithm for agility."""
    return "sha256:" + sha256_hex(canonical_json(value))
