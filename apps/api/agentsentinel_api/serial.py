from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import inspect


def dump(obj: Any, exclude: set[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for c in inspect(obj).mapper.column_attrs:
        k = c.key
        if exclude and k in exclude:
            continue
        v = getattr(obj, k)
        if isinstance(v, uuid.UUID):
            v = str(v)
        elif isinstance(v, (datetime, date)):
            v = v.isoformat()
        out[k.rstrip("_")] = v
    return out


SECRET_FIELDS = {"password_hash", "secret_hash", "token_hash", "csrf_token", "api_key"}


def safe(obj: Any) -> dict[str, Any]:
    return dump(obj, exclude=SECRET_FIELDS)
