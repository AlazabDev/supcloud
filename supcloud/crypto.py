from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings


class SecretDecryptionError(RuntimeError):
    pass


def _fernet() -> Fernet:
    try:
        return Fernet(get_settings().encryption_key.encode("utf-8"))
    except Exception as exc:
        raise RuntimeError("SUPCLOUD_ENCRYPTION_KEY is invalid. Generate it with Fernet.generate_key().") from exc


def encrypt_secret(value: str | None) -> str | None:
    if not value:
        return None
    return _fernet().encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _fernet().decrypt(value.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretDecryptionError("Stored secret cannot be decrypted with SUPCLOUD_ENCRYPTION_KEY") from exc


def mask_secret(value: str | None) -> str:
    if not value:
        return "—"
    if len(value) <= 8:
        return "••••••••"
    return f"{value[:4]}••••{value[-4:]}"
