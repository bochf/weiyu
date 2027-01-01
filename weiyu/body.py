"""把逐帧关键点整理成平滑、可比较的身体信号（按躯干长度归一化）。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import pose as P
from .pose import PoseTrack

QUALITY_JOINTS = [P.L_SHOULDER, P.R_SHOULDER, P.L_ELBOW, P.R_ELBOW,
                  P.L_WRIST, P.R_WRIST, P.L_HIP, P.R_HIP]
MIN_QUALITY = 0.6          # 关键关节平均可见度下限
TORSO_RATIO_RANGE = (0.6, 1.4)   # 躯干长度相对全片中位数的正常范围：
                                 # 超出说明人贴近镜头/出画或骨架错乱，不在这种帧上判定击球


@dataclass
class Side:
    """持拍侧关节索引。"""
    name: str  # "right" / "left"
    shoulder: int
    elbow: int
    wrist: int
    hip: int
    knee: int
    ankle: int


SIDES = {
    "right": Side("right", P.R_SHOULDER, P.R_ELBOW, P.R_WRIST, P.R_HIP, P.R_KNEE, P.R_ANKLE),
    "left": Side("left", P.L_SHOULDER, P.L_ELBOW, P.L_WRIST, P.L_HIP, P.L_KNEE, P.L_ANKLE),
}


def _median_filter(x: np.ndarray, k: int) -> np.ndarray:
    """沿第 0 维做中值滤波（边缘复制），去掉遮挡造成的单帧跳点。"""
    if len(x) < 3 or k <= 1:
        return x.copy()
    r = k // 2
    pad = np.concatenate([np.repeat(x[:1], r, axis=0), x, np.repeat(x[-1:], r, axis=0)])
    win = np.stack([pad[i:i + len(x)] for i in range(k)], axis=0)
    return np.nanmedian(win, axis=0)


def _interp_nan(x: np.ndarray) -> np.ndarray:
    """逐列线性插值填补未检出帧。"""
    out = x.copy()
    flat = out.reshape(len(out), -1)
    t = np.arange(len(out))
    for c in range(flat.shape[1]):
        col = flat[:, c]
        ok = ~np.isnan(col)
        if ok.sum() >= 2 and not ok.all():
            col[~ok] = np.interp(t[~ok], t[ok], col[ok])
    return out


class Body:
    def __init__(self, track: PoseTrack, fps: float, cuts: list[int],
                 width: int, height: int):
        self.track = track
        self.width = width
        self.height = height
        self.fps = fps
        self.n = len(track.detected)
        bounds = [0] + sorted(cuts) + [self.n]
        self.segments = [(s, e) for s, e in zip(bounds[:-1], bounds[1:]) if e > s]
        self.seg_id = np.zeros(self.n, dtype=int)
        for k, (s, e) in enumerate(self.segments):
            self.seg_id[s:e] = k

        k = 5 if fps < 40 else 7
        xy = np.full_like(track.xy, np.nan)
        for s, e in self.segments:
            seg = track.xy[s:e].copy()
            seg[~track.detected[s:e]] = np.nan
            if np.isnan(seg).all():
                continue
            xy[s:e] = _median_filter(_interp_nan(seg), k)
        self.xy = xy  # 平滑后的像素坐标

        sh = (xy[:, P.L_SHOULDER] + xy[:, P.R_SHOULDER]) / 2
        hp = (xy[:, P.L_HIP] + xy[:, P.R_HIP]) / 2
        self.shoulder_mid = sh
        self.hip_mid = hp
        torso_raw = np.linalg.norm(sh - hp, axis=1)
        # 局部躯干长度：0.5 秒中值，作为“身体尺子”，对远近变化自适应
        win = max(3, int(round(fps * 0.5)) | 1)
        torso = np.full(self.n, np.nan)
        for s, e in self.segments:
            torso[s:e] = _median_filter(torso_raw[s:e, None], win)[:, 0]
        self.torso_raw = torso_raw
        self.torso = torso

        q = np.mean(track.vis[:, QUALITY_JOINTS], axis=1)
        q[~track.detected] = 0.0
        self.quality = q
        good0 = track.detected & (q >= MIN_QUALITY) & np.isfinite(torso_raw)
        self.torso_ref = float(np.median(torso_raw[good0])) if good0.any() else float("nan")
        ratio = torso_raw / self.torso_ref if np.isfinite(self.torso_ref) else np.full(self.n, np.nan)
        self.torso_ratio = ratio
        self.good = good0 & (ratio >= TORSO_RATIO_RANGE[0]) & (ratio <= TORSO_RATIO_RANGE[1])

    # ---------- 通用几何 ----------
    def pt(self, t: int, j: int) -> np.ndarray:
        return self.xy[t, j]

    def angle(self, t: int, a: int, b: int, c: int) -> float:
        """关节 b 处夹角（度，二维图像平面）。"""
        v1 = self.xy[t, a] - self.xy[t, b]
        v2 = self.xy[t, c] - self.xy[t, b]
        n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if not (n1 > 0 and n2 > 0):
            return float("nan")
        return float(np.degrees(np.arccos(np.clip(np.dot(v1, v2) / (n1 * n2), -1, 1))))

    def wrist_speed(self, side: Side) -> np.ndarray:
        """手腕速度，单位：躯干长度/秒。不跨剪辑切换。"""
        w = self.xy[:, side.wrist]
        v = np.full(self.n, np.nan)
        for s, e in self.segments:
            if e - s < 3:
                continue
            g = np.gradient(w[s:e], axis=0)  # 像素/帧（中心差分）
            v[s:e] = np.linalg.norm(g, axis=1) * self.fps / self.torso[s:e]
        return v

    def arm_length(self, side: Side) -> float:
        """持拍臂长度参考值（像素）：取高质量帧的 90 分位，减少透视缩短的影响。"""
        s, e, w = side.shoulder, side.elbow, side.wrist
        L = (np.linalg.norm(self.xy[:, s] - self.xy[:, e], axis=1)
             + np.linalg.norm(self.xy[:, e] - self.xy[:, w], axis=1))
        vals = L[self.good & np.isfinite(L)]
        return float(np.percentile(vals, 90)) if len(vals) else float("nan")

    def in_frame(self, t: int, j: int, margin: float = 0.03) -> bool:
        """关节是否在画面内（留 3% 边距）。出画的点是模型猜的，不能当击球点。"""
        x, y = self.xy[t, j]
        return bool(margin * self.width <= x <= (1 - margin) * self.width
                    and margin * self.height <= y <= (1 - margin) * self.height)

    def in_frame_around(self, t: int, joints: list[int], before: int, after: int, margin: float) -> bool:
        """t 之前 before 帧到之后 after 帧内（同一镜头、已检出的帧），这些关节的原始位置都在画面内。
        只看单帧容易被边缘附近的抖动骗过：手臂正在出画时，前后一两帧往往已经出画了。"""
        s, e = self.seg_bounds(t)
        W, H = self.width, self.height
        for k in range(max(s, t - before), min(e, t + after + 1)):
            if not self.track.detected[k]:
                continue
            for j in joints:
                x, y = self.track.xy[k, j]
                if not (margin * W <= x <= (1 - margin) * W and margin * H <= y <= (1 - margin) * H):
                    return False
        return True

    def same_segment(self, a: int, b: int) -> bool:
        return 0 <= a < self.n and 0 <= b < self.n and self.seg_id[a] == self.seg_id[b]

    def seg_bounds(self, t: int) -> tuple[int, int]:
        return self.segments[self.seg_id[t]]

    def frames(self, seconds: float) -> int:
        return max(1, int(round(seconds * self.fps)))
