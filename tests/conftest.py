import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
VIDEOS = ROOT / "test-videos"

# 测试里用 1 MB 分片，确保上传走多分片路径（需在导入 weiyu.config 之前设置）
os.environ.setdefault("WEIYU_CHUNK_MB", "1")
os.environ.setdefault("WEIYU_UPLOAD_DIR", str(ROOT / ".pytest_cache" / "uploads"))
# CI 用普通 pip 安装，weiyu 包在 site-packages 里；明确指定网页目录，测试不依赖安装方式和当前目录
os.environ.setdefault("WEIYU_STATIC_DIR", str(ROOT / "web"))

CASES = {
    "clear": ("高远球测试视频.mp4", 2),
    "smash": ("杀球测试视频.mp4", 1),
    "serve": ("正手发高远球测试视频.mp4", 1),
}


@pytest.fixture(scope="session")
def reports():
    """三段验收视频各分析一次，供多个测试共用（每段 3–5 秒）。"""
    from weiyu.analyzer import analyze

    return {tech: analyze(str(VIDEOS / name), tech, "right") for tech, (name, _) in CASES.items()}
