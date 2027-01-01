"""击球检出。

思路：先按技术找“形状对”的候选时刻，再用挥拍速度、随挥/上送幅度和姿态质量把
引拍、随挥、举拍指向、近镜头乱动等非击球动作筛掉。近镜头、手臂出画的帧至少会被
两条互相独立的条件拒绝（躯干比例、前后几帧持拍臂是否贴近画面边缘），不靠单一阈值，
换一台 CPU、模型输出略有差异时结果也不会翻转。阈值都按躯干长度和秒归一化，
与拍摄距离、分辨率、帧率无关。

- 头顶击球（高远球、杀球、反手高远球）：手腕高于肩的局部最高点 = 击球瞬间，
  之前要有快速挥拍，之后手腕要明显下放。
- 正手发高远球（下手）：手腕在髋部附近的局部最低点之后快速上送，
  击球瞬间取上送加速到峰值速度 70% 的那一帧。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .body import Body, Side

# ---- 头顶击球 ----
OH_MIN_LIFT = 0.35        # 击球瞬间手腕至少高出肩线 0.35 个躯干长
OH_MIN_SPEED = 6.0        # 击球前 0.4 秒内手腕峰值速度下限（躯干长/秒）
OH_MIN_DROP = 1.0         # 击球后 1 秒内手腕至少下放 1 个躯干长（随挥）
OH_PEAK_WIN = 0.25        # 局部最高点的判定窗口（秒，单侧）
OH_NMS = 0.8              # 两拍最小间隔（秒）

# 反手高远球也是头顶击球，沿用同一套检出；但它靠前臂外旋“闪腕”发力，击球后收拍短促，
# 随挥下放和挥拍速度都比正手小，这两个门槛放宽。其余条件（出画、姿态可靠）不变。
BH_MIN_SPEED = 5.0
BH_MIN_DROP = 0.6
OVERHEAD_LIMITS = {          # 技术 → (挥拍速度下限, 随挥下放下限)
    "clear": (OH_MIN_SPEED, OH_MIN_DROP),
    "smash": (OH_MIN_SPEED, OH_MIN_DROP),
    "backhand": (BH_MIN_SPEED, BH_MIN_DROP),
}

# ---- 两种技术共用的可靠性条件 ----
FRAME_MARGIN = 0.07       # 击球前后几帧持拍腕、肘离画面边缘至少 7%：球拍还要比手腕高出一截，
                          # 手腕离边缘更近时球拍已经出画（测试视频里真实击球 ≥ 13%，走近镜头的假动作 ≤ 3%）
FRAME_HALF = 2            # 头顶击球查击球前后各 2 帧；下手发球只查击球及之后 2 帧
SV_FRAME_MARGIN = 0.03    # 下手发球的击球点在腰部，离画面边缘 3% 即可

# ---- 下手发球 ----
SV_MAX_ABOVE_HIP = 0.35   # 最低点手腕不能高于髋线 0.35 个躯干长
SV_MIN_RISE = 1.2         # 之后 0.8 秒内手腕至少上升 1.2 个躯干长
SV_MIN_SPEED = 6.0
SV_LOW_WIN = 0.25
SV_NMS = 1.2


@dataclass
class Hit:
    contact: int
    backswing: int
    follow: int
    side: Side
    peak_speed: float  # 躯干长/秒
    features: dict = field(default_factory=dict)


@dataclass
class Candidate:
    t: int
    ok: bool
    reason: str
    features: dict


def _local_extrema(x: np.ndarray, half: int, mode: str) -> list[int]:
    idx = []
    n = len(x)
    for t in range(n):
        if not np.isfinite(x[t]):
            continue
        lo, hi = max(0, t - half), min(n, t + half + 1)
        w = x[lo:hi]
        w = w[np.isfinite(w)]
        if mode == "max" and x[t] >= w.max() - 1e-9:
            idx.append(t)
        if mode == "min" and x[t] <= w.min() + 1e-9:
            idx.append(t)
    # 平台只保留中间一帧
    out = []
    for t in idx:
        if out and t - out[-1][-1] == 1:
            out[-1].append(t)
        else:
            out.append([t])
    return [g[len(g) // 2] for g in out]


def _nms(cands: list[Candidate], gap: int, key) -> list[Candidate]:
    keep: list[Candidate] = []
    for c in sorted(cands, key=key, reverse=True):
        if all(abs(c.t - k.t) >= gap for k in keep):
            keep.append(c)
    return sorted(keep, key=lambda c: c.t)


def _window(body: Body, t: int, a: float, b: float) -> tuple[int, int]:
    """[t+a 秒, t+b 秒] 截到同一镜头内，返回半开区间。"""
    s, e = body.seg_bounds(t)
    return max(s, t + int(round(a * body.fps))), min(e, t + int(round(b * body.fps)) + 1)


def overhead_candidates(body: Body, side: Side, min_speed: float = OH_MIN_SPEED,
                        min_drop: float = OH_MIN_DROP) -> list[Candidate]:
    w = side.wrist
    lift = (body.shoulder_mid[:, 1] - body.xy[:, w, 1]) / body.torso  # 向上为正
    speed = body.wrist_speed(side)
    out = []
    for t in _local_extrema(lift, body.frames(OH_PEAK_WIN), "max"):
        f = {"lift": float(lift[t])}
        a, b = _window(body, t, -0.4, 0.2)
        f["peak_speed"] = float(np.nanmax(speed[a:b])) if b > a else 0.0
        a2, b2 = _window(body, t, 0.0, 1.0)
        f["drop"] = float(lift[t] - np.nanmin(lift[a2:b2])) if b2 > a2 else 0.0
        f["quality"] = float(body.quality[t])
        f["torso_ratio"] = float(body.torso_ratio[t])
        if not body.good[t]:
            out.append(Candidate(t, False, "姿态不可靠", f)); continue
        if not body.in_frame_around(t, [w, side.elbow], FRAME_HALF, FRAME_HALF, FRAME_MARGIN):
            out.append(Candidate(t, False, "出画", f)); continue
        if f["lift"] < OH_MIN_LIFT:
            out.append(Candidate(t, False, "手腕不够高", f)); continue
        if f["peak_speed"] < min_speed:
            out.append(Candidate(t, False, "挥拍太慢", f)); continue
        if f["drop"] < min_drop:
            out.append(Candidate(t, False, "没有随挥下放", f)); continue
        out.append(Candidate(t, True, "", f))
    return out


def serve_candidates(body: Body, side: Side) -> list[Candidate]:
    w = side.wrist
    y = body.xy[:, w, 1]
    below_hip = (y - body.hip_mid[:, 1]) / body.torso  # 向下为正
    speed = body.wrist_speed(side)
    out = []
    for t in _local_extrema(y, body.frames(SV_LOW_WIN), "max"):  # 图像 y 最大 = 手腕最低
        f = {"below_hip": float(below_hip[t])}
        a, b = _window(body, t, 0.0, 0.8)
        if b - a < 2:
            continue
        seg_y = y[a:b]
        top = a + int(np.nanargmin(seg_y))
        f["rise"] = float((y[t] - y[top]) / body.torso[t])
        f["reach_shoulder"] = bool(y[top] <= body.shoulder_mid[top, 1])
        a3, b3 = _window(body, t, 0.0, 0.4)
        sp = speed[a3:b3]
        f["peak_speed"] = float(np.nanmax(sp)) if len(sp) else 0.0
        f["quality"] = float(body.quality[t])
        f["torso_ratio"] = float(body.torso_ratio[t])
        if not body.good[t]:
            out.append(Candidate(t, False, "姿态不可靠", f)); continue
        if f["below_hip"] < -SV_MAX_ABOVE_HIP:
            out.append(Candidate(t, False, "最低点不在腰髋附近", f)); continue
        if f["rise"] < SV_MIN_RISE or not f["reach_shoulder"]:
            out.append(Candidate(t, False, "上送幅度不够", f)); continue
        if f["peak_speed"] < SV_MIN_SPEED:
            out.append(Candidate(t, False, "挥拍太慢", f)); continue
        # 击球瞬间：最低点之后速度首次达到峰值 70% 的帧（拍头滞后于手腕，
        # 球拍最低、真正触球时手腕已开始上送）
        thr = 0.7 * f["peak_speed"]
        contact = t
        for k in range(a3, b3):
            if speed[k] >= thr:
                contact = k
                break
        f["lowest"] = t
        # 出画检查放在击球瞬间及之后 2 帧：发球引拍可以从画面外挥进来（最低点前后手腕常贴着边），
        # 但击球和上送必须在画面里，否则击球点是模型猜的
        if not body.in_frame_around(contact, [w], 0, FRAME_HALF, SV_FRAME_MARGIN):
            out.append(Candidate(contact, False, "出画", f)); continue
        out.append(Candidate(contact, True, "", f))
    return out


def detect(body: Body, technique: str, side: Side) -> tuple[list[Hit], list[Candidate]]:
    if technique == "serve":
        cands = serve_candidates(body, side)
        kept = _nms([c for c in cands if c.ok], body.frames(SV_NMS), key=lambda c: c.features["rise"])
    else:
        min_speed, min_drop = OVERHEAD_LIMITS[technique]
        cands = overhead_candidates(body, side, min_speed, min_drop)
        kept = _nms([c for c in cands if c.ok], body.frames(OH_NMS), key=lambda c: c.features["peak_speed"])
    hits = [_phases(body, technique, side, c) for c in kept]
    return hits, cands


def _phases(body: Body, technique: str, side: Side, c: Candidate) -> Hit:
    """给击球瞬间配上引拍帧和随挥帧（用于关键帧和随挥指标）。"""
    t = c.t
    w = side.wrist
    y = body.xy[:, w, 1]
    s, e = body.seg_bounds(t)
    ok_w = np.array([body.track.vis[k, w] >= 0.5 and body.in_frame(k, w) for k in range(body.n)])
    if technique == "serve":
        low = c.features.get("lowest", t)
        # 引拍：击球前 0.15–0.8 秒内手腕离髋部中心最远（后摆最大）的一帧，只看手腕可见且在画面内的帧
        a, b = max(s, low - body.frames(0.8)), max(s, low - body.frames(0.15)) + 1
        d = np.linalg.norm(body.xy[a:b, w] - body.hip_mid[a:b], axis=1) if b > a else np.array([])
        d = np.where(ok_w[a:b], d, -np.inf) if len(d) else d
        back = a + int(np.argmax(d)) if len(d) and np.isfinite(d.max()) else max(s, low - body.frames(0.3))
        # 随挥：击球后 1 秒内手腕最高点（上送终点）
        a2, b2 = t + 1, min(e, t + body.frames(1.0) + 1)
        follow = a2 + int(np.nanargmin(y[a2:b2])) if b2 > a2 else t
    else:
        # 引拍：击球前 0.15–0.7 秒内手腕最低（球拍“挠背”下沉）的一帧。引拍时手腕常被
        # 头或身体挡住、被模型猜到髋部附近，所以只看手腕可见且在画面内的帧
        a, b = max(s, t - body.frames(0.7)), max(s, t - body.frames(0.15)) + 1
        yy = np.where(ok_w[a:b], y[a:b], -np.inf) if b > a else np.array([])
        back = a + int(np.argmax(yy)) if len(yy) and np.isfinite(yy.max()) else max(s, t - body.frames(0.3))
        # 随挥：击球后 1 秒内手腕最低的一帧
        a2, b2 = t + 1, min(e, t + body.frames(1.0) + 1)
        follow = a2 + int(np.nanargmax(y[a2:b2])) if b2 > a2 else t
    return Hit(contact=t, backswing=back, follow=follow, side=side,
               peak_speed=c.features["peak_speed"], features=c.features)
