"""视频解码：统一方向、降采样尺寸与帧率，并检测剪辑切换点。"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .errors import AnalysisError

MAX_SIDE = 960          # 送入姿态模型前把长边缩到这个像素以内，够用且快
TARGET_FPS = 30.0       # 高帧率视频（60/120fps）抽帧到约 30fps，阈值都按秒计
MAX_SECONDS = 30.0      # 只分析前 30 秒，避免超时和意外费用
MIN_SECONDS = 1.0
CUT_RATIO = 4.0         # 帧差超过中位数 4 倍且超过绝对阈值，视为剪辑切换
CUT_ABS = 15.0
JPEG_QUALITY = 92


@dataclass
class DecodedVideo:
    fps: float                      # 分析帧率（抽帧后）
    width: int                      # 分析帧尺寸
    height: int
    source_fps: float
    source_duration: float
    truncated: bool
    frames: list[bytes] = field(repr=False)  # JPEG 编码的帧：30 秒视频解码后常驻内存约 70 MB，
                                             # 而不是原始像素的 1.4 GB（Cloud Run 实例只有 2 GiB）
    cuts: list[int] = field(default_factory=list)  # 新镜头开始的帧号
    # 每个分析帧在原视频里的时间（秒，第一帧为 0）。网页回放原视频时靠它把骨架对到画面上
    times: list[float] = field(default_factory=list)

    @property
    def n(self) -> int:
        return len(self.frames)

    def frame(self, i: int) -> np.ndarray:
        """第 i 帧（BGR）。"""
        return cv2.imdecode(np.frombuffer(self.frames[i], np.uint8), cv2.IMREAD_COLOR)

    @property
    def duration(self) -> float:
        return self.n / self.fps


def decode(path: str) -> DecodedVideo:
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise AnalysisError("无法打开这个视频文件。请换一段 MP4 或 MOV 格式的视频再试。")
    # 手机竖拍视频常带旋转元数据，这里让 OpenCV 按元数据自动转正
    cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)

    src_fps = cap.get(cv2.CAP_PROP_FPS)
    if not src_fps or not np.isfinite(src_fps) or src_fps < 5 or src_fps > 480:
        src_fps = 30.0
    step = max(1, int(round(src_fps / TARGET_FPS))) if src_fps > TARGET_FPS * 1.4 else 1
    fps = src_fps / step
    max_src_frames = int(MAX_SECONDS * src_fps)

    frames: list[bytes] = []
    thumbs: list[np.ndarray] = []
    stamps: list[float] = []
    i = 0
    truncated = False
    scale = None
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if i >= max_src_frames:
            truncated = True
            break
        if i % step == 0:
            if scale is None:
                h, w = frame.shape[:2]
                scale = min(1.0, MAX_SIDE / max(h, w))
            if scale < 1.0:
                frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            if not frames:
                first_shape = frame.shape[:2]
            ok_enc, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            if ok_enc:
                frames.append(buf.tobytes())
                thumbs.append(_thumb(frame))
                stamps.append(cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0)
        i += 1
    cap.release()

    if not frames:
        raise AnalysisError("视频无法解码（可能是格式不受支持或文件已损坏）。请用手机相机重新录制一段再试。")
    if len(frames) / fps < MIN_SECONDS:
        raise AnalysisError("视频太短了。请录制 5–15 秒、包含 1–3 次完整击球的视频。")

    h, w = first_shape
    return DecodedVideo(
        fps=fps, width=w, height=h, source_fps=src_fps,
        source_duration=i / src_fps, truncated=truncated,
        frames=frames, cuts=_find_cuts(thumbs), times=_clean_times(stamps, fps),
    )


def _clean_times(stamps: list[float], fps: float) -> list[float]:
    """用容器里的真实时间戳（可变帧率的手机视频也准）；时间戳缺失或乱序时退回 帧号/帧率。"""
    n = len(stamps)
    t = np.array(stamps, dtype=float)
    if n and np.isfinite(t).all() and (n < 2 or np.all(np.diff(t) > 0)):
        t = t - t[0]
        return [round(float(x), 4) for x in t]
    return [round(i / fps, 4) for i in range(n)]


def _thumb(frame: np.ndarray) -> np.ndarray:
    g = cv2.cvtColor(cv2.resize(frame, (64, 112)), cv2.COLOR_BGR2GRAY)
    return cv2.GaussianBlur(g, (5, 5), 0).astype(np.float32)


def _find_cuts(thumbs: list[np.ndarray]) -> list[int]:
    """用缩略灰度图帧差找剪辑切换。拼接过的视频在切换处关键点会跳变，不能跨切换算速度。"""
    if len(thumbs) < 3:
        return []
    d = np.array([0.0] + [float(np.mean(np.abs(thumbs[j] - thumbs[j - 1]))) for j in range(1, len(thumbs))])
    # d[j] 是第 j 帧与第 j-1 帧的差（d[0] 为占位）
    med = float(np.median(d[1:]))
    return [j for j in range(1, len(d)) if d[j] > CUT_ABS and d[j] > CUT_RATIO * max(med, 1e-3)]
