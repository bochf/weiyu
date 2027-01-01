"""微羽网页服务（FastAPI）。

接口（都在 /api 下，错误统一返回 {"error": "中文说明"}）：
  GET  /api/health                 健康检查
  GET  /api/config                 前端需要的配置（是否要口令、分片大小）
  POST /api/uploads                开始一次上传，返回 upload_id
  PUT  /api/uploads/{id}?offset=N  追加一个分片（原始字节，≤ chunk_mb）
  POST /api/analyze                {"upload_id", "technique", "hand"} → 分析报告
其余路径是 web/ 下的静态网页。
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections import defaultdict, deque
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, accounts
from .analyzer import analyze
from .config import settings
from .errors import AnalysisError, ApiError
from .store import now_iso

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("weiyu")

app = FastAPI(title="微羽 Weiyu", version=__version__, docs_url=None, redoc_url=None)
app.include_router(accounts.router)  # 登录与训练记录；必须在静态网页挂载之前注册

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_analysis_lock = threading.Semaphore(1)
_rate: dict[str, deque] = defaultdict(deque)
_rate_lock = threading.Lock()


@app.exception_handler(ApiError)
async def _api_error(_: Request, exc: ApiError):
    return JSONResponse({"error": exc.message}, status_code=exc.status)


@app.exception_handler(AnalysisError)
async def _analysis_error(_: Request, exc: AnalysisError):
    return JSONResponse({"error": exc.message}, status_code=exc.status)


@app.exception_handler(Exception)
async def _unexpected(_: Request, exc: Exception):
    log.exception("unexpected error")
    return JSONResponse({"error": "服务器分析时出错了。请换一段视频再试；如果一直出错，请把视频发给作者排查。"},
                        status_code=500)


# ---------- 工具 ----------

def _check_code(request: Request) -> None:
    if not settings.access_code:
        return
    # 浏览器的请求头只能放 ASCII，前端用 encodeURIComponent 编码口令，这里解码，所以中文口令也能用
    given = unquote(request.headers.get("x-access-code", "")).strip()
    if not hmac.compare_digest(given.encode(), settings.access_code.encode()):
        raise ApiError("访问口令不对。请向分享链接的球友要口令。", 401)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


def _check_rate(request: Request) -> None:
    ip = _client_ip(request)
    now = time.time()
    with _rate_lock:
        q = _rate[ip]
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= settings.rate_limit_per_hour:
            wait = int(3600 - (now - q[0])) // 60 + 1
            raise ApiError(f"这一小时分析次数已达上限（{settings.rate_limit_per_hour} 次），请 {wait} 分钟后再试。", 429)
        q.append(now)


def _upload_path(upload_id: str):
    if not _ID_RE.match(upload_id):
        raise ApiError("上传编号无效，请重新选择视频。", 400)
    return settings.upload_dir / f"{upload_id}.video"


def _cleanup_old_uploads() -> None:
    if not settings.upload_dir.exists():
        return
    now = time.time()
    for p in settings.upload_dir.iterdir():
        try:
            if now - p.stat().st_mtime > settings.upload_ttl_seconds:
                p.unlink()
        except OSError:
            pass


# ---------- 接口 ----------

@app.get("/api/health")
def health():
    return {"ok": True, "service": "weiyu", "version": __version__}


@app.get("/api/config")
def config():
    return {
        "access_code_required": bool(settings.access_code),
        "chunk_bytes": settings.chunk_mb * 1024 * 1024,
        "max_upload_bytes": settings.max_upload_mb * 1024 * 1024,
        "version": __version__,
    }


@app.post("/api/uploads")
def create_upload(request: Request):
    _check_code(request)
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_old_uploads()
    free = shutil.disk_usage(settings.upload_dir).free
    if free < settings.max_upload_mb * 1024 * 1024:
        raise ApiError("服务器临时空间不足，请稍后再试。", 503)
    upload_id = uuid.uuid4().hex
    _upload_path(upload_id).touch()
    return {"upload_id": upload_id}


@app.put("/api/uploads/{upload_id}")
async def append_chunk(upload_id: str, offset: int, request: Request):
    _check_code(request)
    path = _upload_path(upload_id)
    if not path.exists():
        raise ApiError("上传已过期，请重新选择视频。", 404)
    size = path.stat().st_size
    if offset != size:
        # 重试或乱序：告诉前端服务器实际已收到多少字节
        return JSONResponse({"error": "分片位置不一致", "received": size}, status_code=409)
    body = await request.body()
    if len(body) > settings.chunk_mb * 1024 * 1024 + 1024:
        raise ApiError("分片太大。", 413)
    if size + len(body) > settings.max_upload_mb * 1024 * 1024:
        path.unlink(missing_ok=True)
        raise ApiError(f"视频超过 {settings.max_upload_mb} MB。请只录 5–15 秒，或在相机设置里改用 1080p。", 413)
    with open(path, "ab") as f:
        f.write(body)
    return {"received": size + len(body)}


class AnalyzeRequest(BaseModel):
    upload_id: str
    technique: str
    hand: str = "right"


@app.post("/api/analyze")
async def analyze_upload(req: AnalyzeRequest, request: Request):
    _check_code(request)
    path = _upload_path(req.upload_id)
    if not path.exists() or path.stat().st_size == 0:
        raise ApiError("没有收到视频，或上传已过期。请重新选择视频。", 404)
    _check_rate(request)

    def run():
        if not _analysis_lock.acquire(timeout=settings.queue_wait_seconds):
            raise ApiError("现在有人正在分析，排队超时了。请过一分钟再点“开始分析”。", 503)
        try:
            return analyze(str(path), req.technique, req.hand)
        finally:
            _analysis_lock.release()

    try:
        report = await run_in_threadpool(run)
    finally:
        path.unlink(missing_ok=True)
    # 训练记录只在用户点“保存”时才写入；这里只发一张 24 小时内有效的保存凭证
    report["analyzed_at"] = now_iso()
    report["record_token"] = accounts.issue_record_token(
        report["technique"], report["overall_score"], report["analyzed_at"])
    return report


# ---------- 静态网页 ----------

@app.get("/")
def index():
    return FileResponse(settings.static_dir / "index.html", headers={"Cache-Control": "no-cache"})


if settings.static_dir.exists():
    app.mount("/", StaticFiles(directory=settings.static_dir), name="web")


def main() -> None:  # 本地运行：python -m weiyu.server
    import uvicorn

    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port, workers=1)


if __name__ == "__main__":
    main()
