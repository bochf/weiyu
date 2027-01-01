"""微信登录（OAuth 2.0 网页授权）。

两种入口，换取 token 和拉取用户信息的接口相同，只有跳转的授权地址不同：
- 服务号网页授权（mode="mp"）：在微信里打开网页时使用。仅已认证服务号（开发阶段可用接口测试号）支持。
- 开放平台网站应用（mode="open"）：微信以外的浏览器里扫码登录（可选）。

只访问微信的固定域名；AppSecret 和 access_token 只在服务端使用，不写日志、不发给浏览器。
文档：https://developers.weixin.qq.com/doc/oplatform/developers/dev/auth/h5.md
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from typing import Callable

log = logging.getLogger(__name__)

AUTHORIZE = {
    "mp": ("https://open.weixin.qq.com/connect/oauth2/authorize", "snsapi_userinfo"),
    "open": ("https://open.weixin.qq.com/connect/qrconnect", "snsapi_login"),
}
API = "https://api.weixin.qq.com"
TIMEOUT = 8

HttpGet = Callable[[str, dict], dict]


class WeChatError(Exception):
    def __init__(self, errcode, message: str):
        super().__init__(f"{errcode}: {message}")
        self.errcode = errcode
        self.message = message


def authorize_url(mode: str, appid: str, redirect_uri: str, state: str) -> str:
    """授权跳转地址。微信会对参数顺序做强匹配校验，顺序必须是 appid、redirect_uri、
    response_type、scope、state，结尾必须带 #wechat_redirect。"""
    base, scope = AUTHORIZE[mode]
    q = (f"appid={urllib.parse.quote(appid)}"
         f"&redirect_uri={urllib.parse.quote(redirect_uri, safe='')}"
         f"&response_type=code&scope={scope}&state={urllib.parse.quote(state)}")
    return f"{base}?{q}#wechat_redirect"


def _http_get(url: str, params: dict) -> dict:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"User-Agent": "weiyu"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # 固定的微信域名，不含用户输入的地址
        return json.loads(resp.read().decode("utf-8"))


def _checked(data: dict, what: str) -> dict:
    if not isinstance(data, dict):
        raise WeChatError(-1, f"{what}返回格式不对")
    code = data.get("errcode")
    if code not in (None, 0):
        log.warning("wechat %s failed: errcode=%s", what, code)  # 不记录 errmsg 以外的任何内容
        raise WeChatError(code, str(data.get("errmsg", "")))
    return data


def exchange_code(appid: str, secret: str, code: str, http_get: HttpGet = _http_get) -> dict:
    """用 code 换网页授权 access_token 和 openid（code 只能用一次，5 分钟过期）。"""
    return _checked(http_get(f"{API}/sns/oauth2/access_token", {
        "appid": appid, "secret": secret, "code": code, "grant_type": "authorization_code"}), "换取授权")


def fetch_userinfo(access_token: str, openid: str, http_get: HttpGet = _http_get) -> dict:
    return _checked(http_get(f"{API}/sns/userinfo", {
        "access_token": access_token, "openid": openid, "lang": "zh_CN"}), "获取用户信息")


def safe_avatar(url: str) -> str:
    """头像地址只接受 https；微信头像域名（*.qlogo.cn）的 http 地址改成 https。
    用户没有头像时为空。"""
    url = (url or "").strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "http" and (parts.hostname or "").endswith(".qlogo.cn"):
        url = urllib.parse.urlunsplit(("https",) + tuple(parts[1:]))
    return url if url.startswith("https://") else ""
