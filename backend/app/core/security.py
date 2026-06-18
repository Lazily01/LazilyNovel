"""
安全工具。
- Fernet 对称加密（用于存储用户的 LLM API Key）
- Fernet key 由 settings.secret_key 派生（HKDF），避免再多一个 env
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings
from app.exceptions import Unauthorized

# ─── Fernet（API Key 加密存储） ─────────────────────────
def _derive_fernet_key() -> bytes:
    """SECRET_KEY → 32 字节 → urlsafe base64，符合 Fernet 要求。"""
    raw = settings.secret_key.get_secret_value().encode("utf-8")
    digest = hashlib.sha256(raw + b":fernet").digest()
    return base64.urlsafe_b64encode(digest)


_fernet = Fernet(_derive_fernet_key())


def encrypt_secret(plaintext: str) -> bytes:
    """加密任意字符串（API Key）。返回 bytes，存 BYTEA 字段。"""
    return _fernet.encrypt(plaintext.encode("utf-8"))


def decrypt_secret(ciphertext: bytes) -> str:
    try:
        return _fernet.decrypt(ciphertext).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise Unauthorized("Stored secret is corrupted") from exc


def decode_secret_safe(ciphertext: bytes | None) -> str | None:
    """解密，失败时返回 None（用于读取用户 API Key 等可选字段）。"""
    if not ciphertext:
        return None
    try:
        return _fernet.decrypt(ciphertext).decode("utf-8")
    except (InvalidToken, ValueError):
        return None



