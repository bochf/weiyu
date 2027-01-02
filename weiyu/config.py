"""运行配置，全部来自环境变量，方便本地和 Cloud Run 用同一份代码。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _default_static_dir() -> Path:
    """网页文件所在目录（没设 WEIYU_STATIC_DIR 时）。

    源码运行或可编辑安装时包就在仓库里，用仓库的 web/；普通 pip 安装后包在 site-packages 里，
    旁边没有 web/，这时用当前目录下的 web/（在仓库根目录运行时就是它）。Docker 里用环境变量指定。
    """
    for p in (ROOT / "web", Path.cwd() / "web"):
        if (p / "index.html").is_file():
            return p
    return ROOT / "web"



def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    # 访问口令：留空表示公开访问；设置后网页会先要求输入口令（也可用 ?code=口令 的链接直接进入）
    access_code: str = os.environ.get("WEIYU_ACCESS_CODE", "").strip()
    max_upload_mb: int = _int("WEIYU_MAX_UPLOAD_MB", 200)
    chunk_mb: int = _int("WEIYU_CHUNK_MB", 8)  # Cloud Run 单个请求上限 32 MiB，分片上传绕开这个限制
    # 每个 IP 每小时最多分析次数，防止链接外传后被刷（也就是防意外扣费的最后一道闸）
    rate_limit_per_hour: int = _int("WEIYU_RATE_LIMIT_PER_HOUR", 30)
    # 同时只跑一个分析；排队等待超过这个秒数就返回“忙”
    queue_wait_seconds: int = _int("WEIYU_QUEUE_WAIT_SECONDS", 90)
    upload_ttl_seconds: int = _int("WEIYU_UPLOAD_TTL_SECONDS", 900)
    upload_dir: Path = Path(os.environ.get("WEIYU_UPLOAD_DIR", "/tmp/weiyu-uploads"))
    static_dir: Path = Path(os.environ.get("WEIYU_STATIC_DIR") or _default_static_dir())

    # ---- 用户与训练记录 ----
    # 签名密钥：用于登录 Cookie 和“保存记录”凭证。不设置时登录和训练记录功能整体关闭，
    # 分析功能照常可用。线上放在 Secret Manager 里，一旦设置不要随意更换（换了所有人要重新登录）。
    secret: str = os.environ.get("WEIYU_SECRET", "")
    # 网站的公开地址（如 https://weiyu-xxx.run.app），用来拼微信登录的回调地址；不设置则按请求推断
    public_url: str = os.environ.get("WEIYU_PUBLIC_URL", "").rstrip("/")
    # Google 登录（OAuth 客户端类型选“Web 应用”）
    google_client_id: str = os.environ.get("WEIYU_GOOGLE_CLIENT_ID", "")
    google_client_secret: str = os.environ.get("WEIYU_GOOGLE_CLIENT_SECRET", "")
    # 微信服务号（或接口测试号）：在微信里打开网页时的网页授权登录（暂未启用，拿到服务号后再配）
    wechat_appid: str = os.environ.get("WEIYU_WECHAT_APPID", "")
    wechat_secret: str = os.environ.get("WEIYU_WECHAT_SECRET", "")
    # 微信开放平台“网站应用”：微信以外的浏览器里扫码登录（可选）
    wechat_open_appid: str = os.environ.get("WEIYU_WECHAT_OPEN_APPID", "")
    wechat_open_secret: str = os.environ.get("WEIYU_WECHAT_OPEN_SECRET", "")
    # 配置网页授权域名时微信要求放在网站根目录的校验文件 MP_verify_<这个值>.txt
    wechat_verify: str = os.environ.get("WEIYU_WECHAT_VERIFY", "")
    # 本地开发用的模拟登录。为防误开，在 Cloud Run 上（有 K_SERVICE 环境变量）一律无效
    dev_login: bool = os.environ.get("WEIYU_DEV_LOGIN") == "1" and not os.environ.get("K_SERVICE")
    # 存储：Cloud Run 上默认 Firestore（免费额度内），本地和测试默认 SQLite 文件
    store: str = os.environ.get("WEIYU_STORE") or ("firestore" if os.environ.get("K_SERVICE") else "sqlite")
    sqlite_path: Path = Path(os.environ.get("WEIYU_SQLITE_PATH") or (Path.cwd() / ".data" / "weiyu.db"))
    session_days: int = _int("WEIYU_SESSION_DAYS", 30)

    @property
    def google(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def wechat_mp(self) -> bool:
        return bool(self.wechat_appid and self.wechat_secret)

    @property
    def wechat_open(self) -> bool:
        return bool(self.wechat_open_appid and self.wechat_open_secret)

    @property
    def accounts_enabled(self) -> bool:
        """登录和训练记录是否可用：要有签名密钥，并且至少有一种登录方式。"""
        return bool(self.secret) and (self.google or self.wechat_mp or self.wechat_open or self.dev_login)


settings = Settings()
