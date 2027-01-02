"""Google 登录（OpenID Connect 服务端授权码流程 + PKCE）。

只请求 openid profile：拿到 Google 账号的固定标识 sub、名字和头像，不要邮箱。

关于 ID 令牌的签名：令牌是服务端用 client_secret 通过 HTTPS 直接从 Google 的 token 接口拿到的，
没有经过浏览器或第三方。Google 文档说明这种情况下可以确信令牌来自 Google，无需再验签名；
这里仍然校验签发方、受众（client_id）、过期时间和 nonce。
文档：https://developers.google.com/identity/openid-connect/openid-connect
注意：Google 禁止在应用内嵌浏览器（微信、LinkedIn 等的内置浏览器）里登录，会报 disallowed_useragent。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
SCOPE = "openid profile"
TIMEOUT = 8
CLOCK_SKEW = 60

HttpPost = Callable[[str, dict], dict]


class GoogleError(Exception):
    pass


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def pkce_pair() -> tuple[str, str]:
    """PKCE：返回 (code_verifier, code_challenge)，方法 S256。"""
    verifier = secrets.token_urlsafe(48)
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def authorize_url(client_id: str, redirect_uri: str, state: str, nonce: str, code_challenge: str) -> str:
    params = {
        "client_id": client_id,
        "response_type": "code",
        "scope": SCOPE,
        "redirect_uri": redirect_uri,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{AUTH_URL}?{urllib.parse.urlencode(params, quote_via=urllib.parse.quote)}"


def _http_post(url: str, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "weiyu"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # 固定的 Google 地址
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:   # Google 出错时也返回 JSON（如 invalid_grant）
        try:
            return json.loads(e.read().decode("utf-8"))
        except ValueError:
            return {"error": f"http_{e.code}"}


def exchange_code(client_id: str, client_secret: str, code: str, redirect_uri: str,
                  code_verifier: str, http_post: HttpPost = _http_post) -> dict:
    data = http_post(TOKEN_URL, {
        "code": code, "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code", "code_verifier": code_verifier,
    })
    if not isinstance(data, dict) or data.get("error") or not data.get("id_token"):
        err = data.get("error") if isinstance(data, dict) else "bad_response"
        log.warning("google token exchange failed: %s", err)   # 只记错误码
        raise GoogleError(f"token: {err}")
    return data


def parse_id_token(id_token: str, client_id: str, nonce: str, now: float | None = None) -> dict:
    """解出 ID 令牌里的声明并校验；任何一项不对都抛 GoogleError。"""
    try:
        _, payload, _ = id_token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, TypeError) as e:
        raise GoogleError("id_token 格式不对") from e
    now = time.time() if now is None else now
    aud = claims.get("aud")
    if claims.get("iss") not in ISSUERS:
        raise GoogleError("iss")
    if aud != client_id and not (isinstance(aud, list) and client_id in aud):
        raise GoogleError("aud")
    if float(claims.get("exp", 0)) + CLOCK_SKEW < now:
        raise GoogleError("exp")
    if not nonce or not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise GoogleError("nonce")
    if not claims.get("sub"):
        raise GoogleError("sub")
    return claims


def safe_picture(url: str) -> str:
    url = (url or "").strip()
    return url if url.startswith("https://") else ""
