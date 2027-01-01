"""登录与训练记录接口。

  GET    /api/me                      当前用户（未登录为 null）和可用的登录方式
  GET    /auth/wechat/login           跳转微信授权（必须由用户点击发起）
  GET    /auth/wechat/callback        微信回调：校验 state → 换 token → 拉昵称头像 → 登录
  GET    /auth/dev/login?name=        本地开发用的模拟登录（线上无效）
  POST   /api/logout                  退出登录
  DELETE /api/me                      删除账号和全部训练记录
  GET    /api/history?technique=      训练记录（可按动作筛选）和统计
  POST   /api/history                 {"record_token"}：保存一条分析结果
  DELETE /api/history/{id}            删除一条记录

所有改动数据的接口都要求登录，并要求带 X-Weiyu: 1 请求头（浏览器跨站提交表单带不上，
防止别的网站诱导已登录用户删记录）。用户只能读写自己的记录：用户名只从签名 Cookie 里取。
"""

from __future__ import annotations

import logging
import re
import secrets
import urllib.parse

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel

from . import tokens, wechat
from .config import settings as _default_settings
from .errors import ApiError
from .store import Record, get_store, username_for

log = logging.getLogger("weiyu.accounts")
router = APIRouter()

SESSION_COOKIE = "weiyu_session"
OAUTH_COOKIE = "weiyu_oauth"
OAUTH_TTL = 600
RECORD_TTL = 24 * 3600        # 分析完 24 小时内可以决定是否保存
TECHNIQUES = ("clear", "smash", "serve", "backhand")
_RID = re.compile(r"^[0-9a-f]{20}$")


def S():
    """当前配置（测试里会替换 accounts.settings）。"""
    return settings


settings = _default_settings


# ---------- 会话 ----------

def _https(request: Request) -> bool:
    if S().public_url.startswith("https://"):
        return True
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


def _set_cookie(resp, request: Request, name: str, value: str, max_age: int) -> None:
    resp.set_cookie(name, value, max_age=max_age, httponly=True, samesite="lax",
                    secure=_https(request), path="/")


def _login(resp, request: Request, username: str) -> None:
    token = tokens.sign({"u": username}, S().secret, tokens.SESSION, S().session_days * 86400)
    _set_cookie(resp, request, SESSION_COOKIE, token, S().session_days * 86400)


def current_user(request: Request):
    if not S().accounts_enabled:
        return None
    data = tokens.verify(request.cookies.get(SESSION_COOKIE), S().secret, tokens.SESSION)
    if not data:
        return None
    return get_store(S()).get_user(str(data.get("u", "")))  # 账号已删除时返回 None


def _require_user(request: Request):
    if not S().accounts_enabled:
        raise ApiError("训练记录功能还没开通。", 404)
    user = current_user(request)
    if not user:
        raise ApiError("请先登录。", 401)
    return user


def _require_same_site(request: Request) -> None:
    if request.headers.get("x-weiyu") != "1":
        raise ApiError("请求来源不对，请刷新页面后重试。", 403)


def _public_base(request: Request) -> str:
    if S().public_url:
        return S().public_url
    proto = "https" if _https(request) else "http"
    return f"{proto}://{request.headers.get('host', request.url.netloc)}"


def _back(request: Request, **params) -> RedirectResponse:
    q = f"?{urllib.parse.urlencode(params)}" if params else ""
    return RedirectResponse(f"/{q}", status_code=302)


# ---------- 登录 ----------

@router.get("/api/me")
def me(request: Request):
    s = S()
    user = current_user(request)
    return {
        "user": user.to_dict() if user else None,
        "login": {
            "enabled": s.accounts_enabled,
            "wechat_mp": s.accounts_enabled and s.wechat_mp,
            "wechat_open": s.accounts_enabled and s.wechat_open,
            "dev": s.accounts_enabled and s.dev_login,
        },
    }


@router.get("/auth/wechat/login")
def wechat_login(request: Request):
    s = S()
    if not s.accounts_enabled or not (s.wechat_mp or s.wechat_open):
        return _back(request, login_error="not_configured")
    in_wechat = "micromessenger" in request.headers.get("user-agent", "").lower()
    if in_wechat and s.wechat_mp:
        mode, appid = "mp", s.wechat_appid
    elif not in_wechat and s.wechat_open:
        mode, appid = "open", s.wechat_open_appid
    elif s.wechat_mp:
        return _back(request, login_error="open_in_wechat")   # 只有服务号：必须在微信里打开
    else:
        mode, appid = "open", s.wechat_open_appid
    state = secrets.token_urlsafe(16)
    redirect_uri = f"{_public_base(request)}/auth/wechat/callback"
    resp = RedirectResponse(wechat.authorize_url(mode, appid, redirect_uri, state), status_code=302)
    _set_cookie(resp, request, OAUTH_COOKIE,
                tokens.sign({"state": state, "mode": mode}, s.secret, tokens.OAUTH, OAUTH_TTL), OAUTH_TTL)
    return resp


def _http_get(url: str, params: dict) -> dict:  # 测试里替换
    return wechat._http_get(url, params)


@router.get("/auth/wechat/callback")
def wechat_callback(request: Request, code: str = "", state: str = ""):
    s = S()
    if not s.accounts_enabled:
        return _back(request, login_error="not_configured")
    saved = tokens.verify(request.cookies.get(OAUTH_COOKIE), s.secret, tokens.OAUTH)
    if not saved or not state or not secrets.compare_digest(str(saved.get("state", "")), state):
        log.warning("wechat callback: state mismatch or expired")
        return _clear_oauth(_back(request, login_error="state"), request)
    if not code:  # 用户拒绝授权时没有 code
        return _clear_oauth(_back(request, login_error="denied"), request)
    mode = saved.get("mode", "mp")
    appid, secret = (s.wechat_appid, s.wechat_secret) if mode == "mp" else (s.wechat_open_appid, s.wechat_open_secret)
    try:
        tok = wechat.exchange_code(appid, secret, code, http_get=_http_get)
        if str(tok.get("is_snapshotuser", "")) == "1":   # 快照页模式下的虚拟账号，不是真实用户
            return _clear_oauth(_back(request, login_error="snapshot"), request)
        info = wechat.fetch_userinfo(tok["access_token"], tok["openid"], http_get=_http_get)
    except (wechat.WeChatError, KeyError, OSError, ValueError) as e:
        log.warning("wechat login failed: %s", type(e).__name__)
        return _clear_oauth(_back(request, login_error="wechat"), request)

    # 同一开放平台下多个应用共用 unionid；没有时用 appid+openid（openid 只在同一个应用内唯一）
    subject = info.get("unionid") or tok.get("unionid") or f"{appid}:{tok['openid']}"
    username = username_for("wechat", subject)
    nickname = (str(info.get("nickname") or "微信用户")).strip()[:32]
    user = get_store(s).upsert_user(username, nickname, wechat.safe_avatar(info.get("headimgurl", "")), "wechat")
    log.info("login ok: %s", user.username)
    resp = _back(request, login="ok")
    _login(resp, request, user.username)
    return _clear_oauth(resp, request)


def _clear_oauth(resp, request: Request):
    resp.delete_cookie(OAUTH_COOKIE, path="/")
    return resp


@router.get("/auth/dev/login")
def dev_login(request: Request, name: str = "测试球友"):
    s = S()
    if not (s.accounts_enabled and s.dev_login):
        raise ApiError("模拟登录只在本地开发时可用。", 404)
    nickname = (name or "测试球友").strip()[:32] or "测试球友"
    user = get_store(s).upsert_user(username_for("dev", nickname), nickname, "", "dev")
    resp = _back(request, login="ok")
    _login(resp, request, user.username)
    return resp


@router.post("/api/logout")
def logout(request: Request):
    _require_same_site(request)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@router.delete("/api/me")
def delete_me(request: Request):
    _require_same_site(request)
    user = _require_user(request)
    get_store(S()).delete_user(user.username)
    log.info("account deleted: %s", user.username)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


# ---------- 训练记录 ----------

def issue_record_token(technique: str, score: int, at: str) -> str | None:
    """分析完成时签发“保存这条记录”的凭证。凭证不绑定用户：没登录的人分析完再登录也能保存。"""
    if not S().accounts_enabled:
        return None
    return tokens.sign({"t": technique, "s": int(score), "at": at}, S().secret, tokens.RECORD, RECORD_TTL)


def _stats(records: list[Record]) -> dict:
    if not records:
        return {"count": 0, "best": None, "average": None, "latest": None}
    scores = [r.score for r in records]
    return {"count": len(records), "best": max(scores), "average": round(sum(scores) / len(scores)),
            "latest": records[0].score}


@router.get("/api/history")
def history(request: Request, technique: str = ""):
    user = _require_user(request)
    if technique and technique not in TECHNIQUES:
        raise ApiError("动作类型不对。", 400)
    all_records = get_store(S()).list_records(user.username)
    counts = {t: 0 for t in TECHNIQUES}
    for r in all_records:
        counts[r.technique] = counts.get(r.technique, 0) + 1
    shown = [r for r in all_records if not technique or r.technique == technique]
    return {"technique": technique or None, "counts": counts, "total": len(all_records),
            "stats": _stats(shown), "records": [r.to_dict() for r in shown]}


class SaveRequest(BaseModel):
    record_token: str


@router.post("/api/history")
def save_record(req: SaveRequest, request: Request):
    _require_same_site(request)
    user = _require_user(request)
    data = tokens.verify(req.record_token, S().secret, tokens.RECORD)
    if not data or data.get("t") not in TECHNIQUES:
        raise ApiError("这次分析已超过 24 小时，不能再保存了。", 400)
    record = Record(tokens.fingerprint(req.record_token), str(data["at"]), str(data["t"]),
                    max(0, min(100, int(data["s"]))))
    get_store(S()).add_record(user.username, record)   # 同一份凭证重复保存只有一条
    return record.to_dict()


@router.delete("/api/history/{record_id}")
def delete_record(record_id: str, request: Request):
    _require_same_site(request)
    user = _require_user(request)
    if not _RID.match(record_id) or not get_store(S()).delete_record(user.username, record_id):
        raise ApiError("没有找到这条记录。", 404)
    return {"ok": True}


# ---------- 微信网页授权域名校验文件 ----------

@router.get("/MP_verify_{token}.txt", include_in_schema=False)
def mp_verify(token: str):
    if S().wechat_verify and secrets.compare_digest(token, S().wechat_verify):
        return PlainTextResponse(S().wechat_verify)
    raise ApiError("not found", 404)
