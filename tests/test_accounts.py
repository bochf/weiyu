"""登录、训练记录和权限的测试。每个限制都同时测“该拒绝的被拒绝”和“该放行的被放行”。"""

import dataclasses
import importlib
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from weiyu import accounts, tokens
from weiyu.store import SQLiteStore, set_store, username_for

WECHAT_UA = "Mozilla/5.0 (iPhone) AppleWebKit Mobile MicroMessenger/8.0.50"
SAFARI_UA = "Mozilla/5.0 (iPhone) AppleWebKit Mobile Safari/604.1"
H = {"X-Weiyu": "1"}
GOOGLE_CID = "cid-123.apps.googleusercontent.com"
CHROME_UA = "Mozilla/5.0 (iPhone) AppleWebKit Mobile CriOS/120 Safari/604.1"


@pytest.fixture()
def env(monkeypatch, tmp_path):
    """开启登录（模拟登录 + 服务号配置），存储换成临时 SQLite。"""
    s = dataclasses.replace(accounts.settings, secret="test-secret", dev_login=True,
                            google_client_id=GOOGLE_CID, google_client_secret="gs",
                            wechat_appid="wxA", wechat_secret="sA",
                            wechat_open_appid="", wechat_open_secret="",
                            public_url="https://weiyu.example", wechat_verify="")
    monkeypatch.setattr(accounts, "settings", s)
    store = SQLiteStore(tmp_path / "t.db")
    set_store(store)
    from weiyu.server import app
    yield {"app": app, "store": store, "db": tmp_path / "t.db"}
    set_store(None)


def client(env) -> TestClient:
    # 会话 Cookie 带 Secure 标记（线上是 https），测试客户端也要走 https 才会把它带回来
    return TestClient(env["app"], base_url="https://testserver")


def dev_login(c: TestClient, name="小明") -> None:
    r = c.get(f"/auth/dev/login?name={name}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/?login=ok"


def token(technique="clear", score=80, at="2027-01-01T10:00:00+00:00") -> str:
    return accounts.issue_record_token(technique, score, at)


# ---------- 开关 ----------

def test_accounts_disabled_without_secret(env, monkeypatch):
    monkeypatch.setattr(accounts, "settings", dataclasses.replace(accounts.settings, secret=""))
    c = client(env)
    assert c.get("/api/me").json()["login"]["enabled"] is False
    assert c.get("/api/history").status_code == 404
    assert accounts.issue_record_token("clear", 80, "t") is None


def test_dev_login_is_off_on_cloud_run(monkeypatch):
    import weiyu.config as cfg

    monkeypatch.setenv("WEIYU_DEV_LOGIN", "1")
    monkeypatch.setenv("K_SERVICE", "weiyu")
    try:
        assert importlib.reload(cfg).settings.dev_login is False
        monkeypatch.delenv("K_SERVICE")
        assert importlib.reload(cfg).settings.dev_login is True
    finally:
        monkeypatch.delenv("WEIYU_DEV_LOGIN")
        importlib.reload(cfg)


def test_dev_login_route_refused_when_disabled(env, monkeypatch):
    monkeypatch.setattr(accounts, "settings", dataclasses.replace(accounts.settings, dev_login=False))
    assert client(env).get("/auth/dev/login?name=x", follow_redirects=False).status_code == 404


# ---------- 需要登录 ----------

def test_history_requires_login(env):
    c = client(env)
    assert c.get("/api/history").status_code == 401
    assert c.post("/api/history", json={"record_token": token()}, headers=H).status_code == 401
    assert c.delete("/api/history/" + "0" * 20, headers=H).status_code == 401
    dev_login(c)
    assert c.get("/api/history").status_code == 200


def test_state_changes_require_same_site_header(env):
    c = client(env)
    dev_login(c)
    assert c.post("/api/history", json={"record_token": token()}).status_code == 403
    assert c.delete("/api/me").status_code == 403
    assert c.get("/api/me").json()["user"] is not None          # 账号没被删
    assert c.post("/api/history", json={"record_token": token()}, headers=H).status_code == 200


def test_tampered_session_cookie_is_anonymous(env):
    c = client(env)
    dev_login(c)
    c.cookies.set(accounts.SESSION_COOKIE, c.cookies.get(accounts.SESSION_COOKIE)[:-3] + "AAA")
    assert c.get("/api/me").json()["user"] is None


# ---------- 训练记录 ----------

def test_save_list_filter_and_delete(env):
    c = client(env)
    dev_login(c)
    t1, t2, t3 = token("clear", 80, "2027-01-01T10:00:00+00:00"), token("smash", 60, "2027-01-02T10:00:00+00:00"), \
        token("clear", 90, "2027-01-03T10:00:00+00:00")
    ids = [c.post("/api/history", json={"record_token": t}, headers=H).json()["id"] for t in (t1, t2, t3)]
    c.post("/api/history", json={"record_token": t1}, headers=H)      # 重复保存同一次分析

    all_ = c.get("/api/history").json()
    assert all_["total"] == 3 and all_["counts"] == {"clear": 2, "smash": 1, "serve": 0, "backhand": 0}
    assert [r["score"] for r in all_["records"]] == [90, 60, 80]       # 新的在前

    clear = c.get("/api/history?technique=clear").json()
    assert [r["technique"] for r in clear["records"]] == ["clear", "clear"]
    assert clear["stats"] == {"count": 2, "best": 90, "average": 85, "latest": 90}
    assert c.get("/api/history?technique=drop").status_code == 400

    assert c.delete(f"/api/history/{ids[0]}", headers=H).status_code == 200
    assert c.get("/api/history").json()["total"] == 2
    assert c.delete(f"/api/history/{ids[0]}", headers=H).status_code == 404


def test_record_contains_only_time_technique_score(env):
    c = client(env)
    dev_login(c)
    rec = c.post("/api/history", json={"record_token": token("serve", 77)}, headers=H).json()
    assert set(rec) == {"id", "time", "technique", "score"}
    assert (rec["technique"], rec["score"]) == ("serve", 77)


def test_user_cannot_see_or_delete_other_users_records(env):
    a, b = client(env), client(env)
    dev_login(a, "甲")
    dev_login(b, "乙")
    rid = a.post("/api/history", json={"record_token": token()}, headers=H).json()["id"]
    assert b.get("/api/history").json()["total"] == 0
    assert b.delete(f"/api/history/{rid}", headers=H).status_code == 404
    assert a.get("/api/history").json()["total"] == 1


@pytest.mark.parametrize("bad", ["forged", "wrong_purpose", "expired", "bad_technique"])
def test_invalid_record_tokens_rejected(env, bad):
    c = client(env)
    dev_login(c)
    secret = accounts.settings.secret
    t = {
        "forged": tokens.sign({"t": "clear", "s": 100, "at": "x"}, "other-secret", tokens.RECORD, 60),
        "wrong_purpose": c.cookies.get(accounts.SESSION_COOKIE),
        "expired": tokens.sign({"t": "clear", "s": 100, "at": "x"}, secret, tokens.RECORD, -1),
        "bad_technique": tokens.sign({"t": "drop", "s": 100, "at": "x"}, secret, tokens.RECORD, 60),
    }[bad]
    assert c.post("/api/history", json={"record_token": t}, headers=H).status_code == 400
    assert c.get("/api/history").json()["total"] == 0


def test_delete_account_removes_user_and_records(env):
    c = client(env)
    dev_login(c, "丙")
    c.post("/api/history", json={"record_token": token()}, headers=H)
    assert c.delete("/api/me", headers=H).status_code == 200
    assert c.get("/api/me").json()["user"] is None
    assert env["store"].get_user(username_for("dev", "丙")) is None
    dev_login(c, "丙")
    assert c.get("/api/history").json()["total"] == 0


def test_logout(env):
    c = client(env)
    dev_login(c)
    assert c.post("/api/logout", headers=H).status_code == 200
    assert c.get("/api/me").json()["user"] is None


# ---------- 微信登录（模拟微信接口） ----------

def fake_wechat(monkeypatch, token_resp=None, info_resp=None):
    calls = []

    def http_get(url, params):
        calls.append((url, dict(params)))
        if url.endswith("/sns/oauth2/access_token"):
            return token_resp or {"access_token": "ACCESS-TOKEN-XYZ", "openid": "openid-1", "expires_in": 7200}
        if url.endswith("/sns/userinfo"):
            return info_resp or {"openid": "openid-1", "nickname": "羽球达人",
                                 "headimgurl": "http://thirdwx.qlogo.cn/mmopen/x/132"}
        raise AssertionError(url)

    monkeypatch.setattr(accounts, "_http_get", http_get)
    return calls


def start_login(c: TestClient, ua=WECHAT_UA) -> str:
    r = c.get("/auth/wechat/login", headers={"User-Agent": ua}, follow_redirects=False)
    assert r.status_code == 302
    return r.headers["location"]


def test_wechat_login_redirect_in_wechat(env):
    c = client(env)
    loc = start_login(c)
    u = urlsplit(loc)
    q = parse_qs(u.query)
    assert loc.startswith("https://open.weixin.qq.com/connect/oauth2/authorize?appid=wxA&redirect_uri=")
    assert loc.endswith("#wechat_redirect")
    assert q["redirect_uri"] == ["https://weiyu.example/auth/wechat/callback"]
    assert q["scope"] == ["snsapi_userinfo"] and q["state"][0]
    assert c.cookies.get(accounts.OAUTH_COOKIE)


def test_wechat_login_outside_wechat_needs_wechat_when_only_mp(env):
    c = client(env)
    loc = start_login(c, ua=SAFARI_UA)
    assert loc == "/?login_error=open_in_wechat"


def test_wechat_login_outside_wechat_uses_qr_when_open_configured(env, monkeypatch):
    monkeypatch.setattr(accounts, "settings", dataclasses.replace(
        accounts.settings, wechat_open_appid="wxOpen", wechat_open_secret="sO"))
    loc = start_login(client(env), ua=SAFARI_UA)
    assert loc.startswith("https://open.weixin.qq.com/connect/qrconnect?appid=wxOpen&")
    assert "scope=snsapi_login" in loc


def test_wechat_callback_success_stores_minimal_user(env, monkeypatch):
    calls = fake_wechat(monkeypatch)
    c = client(env)
    state = parse_qs(urlsplit(start_login(c)).query)["state"][0]
    r = c.get(f"/auth/wechat/callback?code=CODE&state={state}", follow_redirects=False)
    assert r.headers["location"] == "/?login=ok"
    user = c.get("/api/me").json()["user"]
    assert user == {**user, "nickname": "羽球达人", "source": "wechat",
                    "avatar": "https://thirdwx.qlogo.cn/mmopen/x/132",
                    "username": username_for("wechat", "wxA:openid-1")}
    assert set(user) == {"username", "nickname", "avatar", "source", "created_at"}
    assert calls[0][1]["code"] == "CODE"
    import sqlite3

    with sqlite3.connect(env["db"]) as db:                    # 库里所有内容都不含 openid 和 token
        dump = "\n".join(db.iterdump())
    assert "openid-1" not in dump and "ACCESS-TOKEN-XYZ" not in dump and "羽球达人" in dump


def test_wechat_relogin_updates_profile_keeps_records(env, monkeypatch):
    fake_wechat(monkeypatch)
    c = client(env)
    state = parse_qs(urlsplit(start_login(c)).query)["state"][0]
    c.get(f"/auth/wechat/callback?code=C1&state={state}", follow_redirects=False)
    c.post("/api/history", json={"record_token": token()}, headers=H)
    fake_wechat(monkeypatch, info_resp={"openid": "openid-1", "nickname": "改名了", "headimgurl": ""})
    state = parse_qs(urlsplit(start_login(c)).query)["state"][0]
    c.get(f"/auth/wechat/callback?code=C2&state={state}", follow_redirects=False)
    me = c.get("/api/me").json()["user"]
    assert (me["nickname"], me["avatar"]) == ("改名了", "")
    assert c.get("/api/history").json()["total"] == 1


@pytest.mark.parametrize("case", ["wrong_state", "no_cookie", "denied"])
def test_wechat_callback_rejects_bad_state(env, monkeypatch, case):
    calls = fake_wechat(monkeypatch)
    c = client(env)
    state = parse_qs(urlsplit(start_login(c)).query)["state"][0]
    if case == "wrong_state":
        url = "/auth/wechat/callback?code=C&state=someone-elses"
    elif case == "no_cookie":
        c.cookies.clear()
        url = f"/auth/wechat/callback?code=C&state={state}"
    else:
        url = f"/auth/wechat/callback?state={state}"
    r = c.get(url, follow_redirects=False)
    assert "login_error" in r.headers["location"]
    assert c.get("/api/me").json()["user"] is None
    assert calls == []          # 没有去微信换 token


def test_wechat_snapshot_user_rejected(env, monkeypatch):
    fake_wechat(monkeypatch, token_resp={"access_token": "AT", "openid": "o", "is_snapshotuser": 1})
    c = client(env)
    state = parse_qs(urlsplit(start_login(c)).query)["state"][0]
    r = c.get(f"/auth/wechat/callback?code=C&state={state}", follow_redirects=False)
    assert r.headers["location"] == "/?login_error=snapshot"
    assert c.get("/api/me").json()["user"] is None


def test_wechat_api_error(env, monkeypatch):
    fake_wechat(monkeypatch, token_resp={"errcode": 40029, "errmsg": "invalid code"})
    c = client(env)
    state = parse_qs(urlsplit(start_login(c)).query)["state"][0]
    r = c.get(f"/auth/wechat/callback?code=C&state={state}", follow_redirects=False)
    assert r.headers["location"] == "/?login_error=wechat"


def test_mp_verify_file(env, monkeypatch):
    monkeypatch.setattr(accounts, "settings", dataclasses.replace(accounts.settings, wechat_verify="Ab12Cd34"))
    c = client(env)
    r = c.get("/MP_verify_Ab12Cd34.txt")
    assert r.status_code == 200 and r.text == "Ab12Cd34"
    assert c.get("/MP_verify_other.txt").status_code == 404


# ---------- 分析结果带保存凭证 ----------

def test_analyze_issues_record_token(env):
    from conftest import VIDEOS

    c = client(env)
    uid = c.post("/api/uploads").json()["upload_id"]
    data = (VIDEOS / "正手发高远球测试视频.mp4").read_bytes()
    cfg = c.get("/api/config").json()
    for off in range(0, len(data), cfg["chunk_bytes"]):
        c.put(f"/api/uploads/{uid}?offset={off}", content=data[off:off + cfg["chunk_bytes"]])
    r = c.post("/api/analyze", json={"upload_id": uid, "technique": "serve", "hand": "right"}).json()
    payload = tokens.verify(r["record_token"], accounts.settings.secret, tokens.RECORD)
    assert payload["t"] == "serve" and payload["s"] == r["overall_score"] and payload["at"] == r["analyzed_at"]
    assert payload["exp"] - time.time() > 23 * 3600
    # 分析本身不写任何记录：登录后也要用户点保存才写入
    dev_login(c)
    assert c.get("/api/history").json()["total"] == 0
    assert c.post("/api/history", json={"record_token": r["record_token"]}, headers=H).status_code == 200


# ---------- Google 登录（模拟 Google token 接口） ----------

def _b64(d: dict) -> str:
    import base64
    import json
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


def google_start(c: TestClient, ua=CHROME_UA):
    r = c.get("/auth/google/login", headers={"User-Agent": ua}, follow_redirects=False)
    assert r.status_code == 302
    return r.headers["location"]


def fake_google(monkeypatch, c: TestClient, token_resp=None, **claim_overrides):
    """让 token 接口返回一个 ID 令牌；默认声明都正确，可以逐项改坏。"""
    saved = tokens.verify(c.cookies.get(accounts.OAUTH_COOKIE), accounts.settings.secret, tokens.OAUTH)
    claims = {"iss": "https://accounts.google.com", "aud": GOOGLE_CID, "sub": "109876543210",
              "name": "林丹迷", "picture": "https://lh3.googleusercontent.com/a/abc=s96-c",
              "exp": int(time.time()) + 3600, "iat": int(time.time()), "nonce": saved["nonce"] if saved else ""}
    claims.update(claim_overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    posts = []

    def http_post(url, data):
        posts.append((url, dict(data)))
        assert url == "https://oauth2.googleapis.com/token"
        return token_resp or {"access_token": "GOOGLE-ACCESS-XYZ", "expires_in": 3599, "token_type": "Bearer",
                              "id_token": f"{_b64({'alg': 'RS256'})}.{_b64(claims)}.c2ln"}

    monkeypatch.setattr(accounts, "_http_post", http_post)
    return posts, saved


def test_google_login_redirect_uses_pkce_and_minimal_scope(env):
    import base64
    import hashlib

    c = client(env)
    q = parse_qs(urlsplit(google_start(c)).query)
    assert q["client_id"] == [GOOGLE_CID] and q["response_type"] == ["code"]
    assert q["scope"] == ["openid profile"]                      # 不要邮箱
    assert q["redirect_uri"] == ["https://weiyu.example/auth/google/callback"]
    saved = tokens.verify(c.cookies.get(accounts.OAUTH_COOKIE), accounts.settings.secret, tokens.OAUTH)
    assert saved["p"] == "google" and q["state"] == [saved["state"]] and q["nonce"] == [saved["nonce"]]
    expected = base64.urlsafe_b64encode(hashlib.sha256(saved["cv"].encode()).digest()).rstrip(b"=").decode()
    assert q["code_challenge"] == [expected] and q["code_challenge_method"] == ["S256"]


@pytest.mark.parametrize("ua", [WECHAT_UA, "Mozilla/5.0 (iPhone) Mobile [LinkedInApp]"])
def test_google_login_refused_in_app_browsers(env, ua):
    c = client(env)
    assert google_start(c, ua=ua) == "/?login_error=open_in_browser"
    assert c.cookies.get(accounts.OAUTH_COOKIE) is None


def test_google_callback_success_stores_minimal_user(env, monkeypatch):
    c = client(env)
    state = parse_qs(urlsplit(google_start(c)).query)["state"][0]
    posts, saved = fake_google(monkeypatch, c)
    r = c.get(f"/auth/google/callback?code=GCODE&state={state}", follow_redirects=False)
    assert r.headers["location"] == "/?login=ok"
    me = c.get("/api/me").json()
    assert me["login"]["google"] is True
    user = me["user"]
    assert user["username"] == username_for("google", "109876543210")
    assert (user["nickname"], user["source"]) == ("林丹迷", "google")
    assert user["avatar"] == "https://lh3.googleusercontent.com/a/abc=s96-c"
    sent = posts[0][1]
    assert sent["code"] == "GCODE" and sent["code_verifier"] == saved["cv"] and sent["client_secret"] == "gs"
    assert sent["redirect_uri"] == "https://weiyu.example/auth/google/callback"
    import sqlite3

    with sqlite3.connect(env["db"]) as db:
        dump = "\n".join(db.iterdump())
    assert "109876543210" not in dump and "GOOGLE-ACCESS-XYZ" not in dump and "林丹迷" in dump


@pytest.mark.parametrize("bad, expected", [
    ({"aud": "someone-else.apps.googleusercontent.com"}, "google"),
    ({"iss": "https://evil.example"}, "google"),
    ({"nonce": "replayed-nonce"}, "google"),
    ({"exp": 1000}, "google"),
    ({"sub": None}, "google"),
])
def test_google_callback_rejects_bad_id_token(env, monkeypatch, bad, expected):
    c = client(env)
    state = parse_qs(urlsplit(google_start(c)).query)["state"][0]
    fake_google(monkeypatch, c, **bad)
    r = c.get(f"/auth/google/callback?code=C&state={state}", follow_redirects=False)
    assert r.headers["location"] == f"/?login_error={expected}"
    assert c.get("/api/me").json()["user"] is None


def test_google_token_endpoint_error(env, monkeypatch):
    c = client(env)
    state = parse_qs(urlsplit(google_start(c)).query)["state"][0]
    fake_google(monkeypatch, c, token_resp={"error": "invalid_grant"})
    r = c.get(f"/auth/google/callback?code=C&state={state}", follow_redirects=False)
    assert r.headers["location"] == "/?login_error=google"


@pytest.mark.parametrize("case", ["wrong_state", "no_cookie", "cancelled", "wechat_cookie"])
def test_google_callback_rejects_bad_state_or_cancel(env, monkeypatch, case):
    c = client(env)
    state = parse_qs(urlsplit(google_start(c)).query)["state"][0]
    posts, _ = fake_google(monkeypatch, c)
    url = f"/auth/google/callback?code=C&state={state}"
    if case == "wrong_state":
        url = "/auth/google/callback?code=C&state=someone-elses"
    elif case == "no_cookie":
        c.cookies.clear()
    elif case == "cancelled":
        url = f"/auth/google/callback?error=access_denied&state={state}"
    else:   # 用微信登录发起时的 Cookie 来走 Google 回调
        wx_state = parse_qs(urlsplit(start_login(c)).query)["state"][0]
        url = f"/auth/google/callback?code=C&state={wx_state}"
    r = c.get(url, follow_redirects=False)
    assert r.headers["location"] == ("/?login_error=denied" if case == "cancelled" else "/?login_error=state")
    assert c.get("/api/me").json()["user"] is None
    assert posts == []          # 没有去 Google 换 token


def test_google_relogin_keeps_records_and_updates_profile(env, monkeypatch):
    c = client(env)
    state = parse_qs(urlsplit(google_start(c)).query)["state"][0]
    fake_google(monkeypatch, c)
    c.get(f"/auth/google/callback?code=C1&state={state}", follow_redirects=False)
    c.post("/api/history", json={"record_token": token()}, headers=H)
    state = parse_qs(urlsplit(google_start(c)).query)["state"][0]
    fake_google(monkeypatch, c, name="新名字", picture=None)
    c.get(f"/auth/google/callback?code=C2&state={state}", follow_redirects=False)
    me = c.get("/api/me").json()["user"]
    assert (me["nickname"], me["avatar"]) == ("新名字", "")
    assert c.get("/api/history").json()["total"] == 1
