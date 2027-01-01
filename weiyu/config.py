"""运行配置，全部来自环境变量，方便本地和 Cloud Run 用同一份代码。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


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
    static_dir: Path = Path(os.environ.get("WEIYU_STATIC_DIR", str(ROOT / "web")))


settings = Settings()
