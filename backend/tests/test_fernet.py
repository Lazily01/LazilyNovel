"""
Fernet 加解密测试 —— 验证 LLM API Key 加密存储的核心路径。

覆盖：
- encrypt_secret 输出可被 decrypt_secret 正确还原
- decode_secret_safe 对损坏密文返回 None 而不是抛异常
- decrypt_secret 对损坏密文抛 Unauthorized（不是 InvalidToken / ValueError）
- 不同明文产生不同密文（Fernet 自带 IV，幂等性不保证 == 但解密一致）
"""
from __future__ import annotations

import pytest

from app.core.security import (
    decode_secret_safe,
    decrypt_secret,
    encrypt_secret,
)
from app.exceptions import Unauthorized


class TestFernetRoundTrip:
    def test_basic_round_trip_ascii(self):
        plaintext = "sk-very-real-openai-key-12345"
        ciphertext = encrypt_secret(plaintext)
        assert ciphertext != plaintext.encode("utf-8")
        assert decrypt_secret(ciphertext) == plaintext

    def test_round_trip_unicode(self):
        plaintext = "中文 API Key 也要支持 🔑"
        ciphertext = encrypt_secret(plaintext)
        assert decrypt_secret(ciphertext) == plaintext

    def test_round_trip_empty_string(self):
        # 业务上不该传空，但 Fernet 接受空字符串
        ciphertext = encrypt_secret("")
        assert decrypt_secret(ciphertext) == ""

    def test_two_encryptions_of_same_plaintext_differ(self):
        # Fernet 自带随机 IV，两次加密结果应不同；解密后却相同
        a = encrypt_secret("same-key")
        b = encrypt_secret("same-key")
        assert a != b
        assert decrypt_secret(a) == decrypt_secret(b) == "same-key"


class TestFernetCorruption:
    def test_decrypt_secret_raises_unauthorized_on_corruption(self):
        with pytest.raises(Unauthorized):
            decrypt_secret(b"this-is-not-a-valid-fernet-token")

    def test_decrypt_secret_raises_unauthorized_on_truncated(self):
        valid = encrypt_secret("hello")
        truncated = valid[:-5]  # 砍掉签名末尾
        with pytest.raises(Unauthorized):
            decrypt_secret(truncated)

    def test_decode_secret_safe_returns_none_on_corruption(self):
        assert decode_secret_safe(b"garbage") is None

    def test_decode_secret_safe_returns_none_on_empty(self):
        assert decode_secret_safe(None) is None
        assert decode_secret_safe(b"") is None

    def test_decode_secret_safe_returns_plaintext_on_valid(self):
        ct = encrypt_secret("api-key-x")
        assert decode_secret_safe(ct) == "api-key-x"
