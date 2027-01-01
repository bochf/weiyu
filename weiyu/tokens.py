"""签名凭证（HMAC-SHA256，只用标准库）。

同一种格式用于三种用途：登录会话、微信登录的 state、“保存这条训练记录”的凭证。
用途写进签名里，某一种用途签出来的凭证不能拿去冒充另一种用途。
凭证内容是可读的（base64 JSON），不要往里放秘密，只保证不能被篡改和伪造。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

SESSION = "session"
OAUTH = "oauth"
RECORD = "record"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _mac(secret: str, purpose: str, body: str) -> str:
    return _b64(hmac.new(secret.encode(), f"{purpose}.{body}".encode(), hashlib.sha256).digest())


def sign(payload: dict, secret: str, purpose: str, ttl_seconds: int) -> str:
    if not secret:
        raise ValueError("签名密钥未配置")
    data = dict(payload, exp=int(time.time()) + int(ttl_seconds))
    body = _b64(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode())
    return f"{body}.{_mac(secret, purpose, body)}"


def verify(token: str | None, secret: str, purpose: str) -> dict | None:
    """签名正确、用途一致且没过期时返回内容，否则返回 None。"""
    if not token or not secret or token.count(".") != 1:
        return None
    body, mac = token.split(".")
    if not hmac.compare_digest(mac, _mac(secret, purpose, body)):
        return None
    try:
        data = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or int(data.get("exp", 0)) < time.time():
        return None
    return data


def fingerprint(token: str) -> str:
    """凭证的短指纹，用作训练记录的编号：同一份凭证保存两次只会得到一条记录。"""
    return hashlib.sha256(token.encode()).hexdigest()[:20]
