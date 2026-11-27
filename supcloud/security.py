from __future__ import annotations

import secrets
from functools import wraps
from urllib.parse import urlparse

from flask import abort, request, session


def csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf() -> None:
    submitted = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", "")
    expected = session.get("csrf_token", "")
    if not expected or not submitted or not secrets.compare_digest(submitted, expected):
        abort(400, description="Invalid CSRF token")


def csrf_protected(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        validate_csrf()
        return view_func(*args, **kwargs)

    return wrapped


def safe_next_url(value: str | None, fallback: str) -> str:
    if not value:
        return fallback
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc or not value.startswith("/"):
        return fallback
    return value
