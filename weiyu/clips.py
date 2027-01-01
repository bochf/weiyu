"""动作片段：报告里每一拍的慢动作回放。

服务端不转码、不回传视频：网页直接播放用户手机上的原视频，只按这里给出的时间段播放，
并按逐帧关键点在画面上画骨架。这样不占服务器 CPU 和流量，画质也是原画质。

返回的坐标都按分析帧尺寸归一化到 0–1，时间是原视频时间轴上的秒数
（与浏览器 <video>.currentTime 一致，见 video.times）。
"""

from __future__ import annotations

import numpy as np

from . import pose as P
from .body import Body
from .keyframes import OUT_H, OUT_W, crop_box, crop_image, encode_jpeg
from .strokes import Hit

PAD_BEFORE = 0.5   # 引拍之前多放 0.5 秒
PAD_AFTER = 0.5    # 随挥之后多放 0.5 秒


def build(body: Body, video, hit: Hit, contact_labels: list[tuple[int, str]]) -> dict:
    seg_s, seg_e = body.seg_bounds(hit.contact)
    # 不跨剪辑切换：原视频在切换点画面会跳，片段必须停在同一个镜头里
    s = max(seg_s, hit.backswing - body.frames(PAD_BEFORE))
    e = min(seg_e - 1, hit.follow + body.frames(PAD_AFTER))
    frames = list(range(s, e + 1))
    times = video.times

    x0, y0, x1, y1 = crop_box(body, frames, robust=True)
    W, H = body.width, body.height
    joints = P.DRAWN_POINTS
    index = {j: k for k, j in enumerate(joints)}

    def norm(t: int, j: int):
        p = body.track.xy[t, j]
        if not body.track.detected[t] or not np.isfinite(p).all():
            return None
        return [round(float(p[0] / W), 4), round(float(p[1] / H), 4)]

    track = [[round(times[t], 4), [norm(t, j) for j in joints]] for t in frames]
    # 手腕轨迹用平滑后的位置（与指标计算一致），原始关键点在快速挥拍时会抖成锯齿
    sw = body.xy[frames, hit.side.wrist]
    trail = [None if not np.isfinite(p).all() else [round(float(p[0] / W), 4), round(float(p[1] / H), 4)]
             for p in sw]
    side = hit.side
    # 片段结束时间取最后一帧再往后半帧，保证最后一帧能显示出来
    dt = (times[e] - times[e - 1]) if e > s else 1.0 / body.fps
    poster = crop_image(video.frame(hit.contact), (x0, y0, x1, y1), W, H)
    return {
        "start": round(times[s], 4),
        "end": round(times[e] + dt * 0.5, 4),
        "contact": round(times[hit.contact], 4),
        "crop": [round(x0 / W, 4), round(y0 / H, 4), round((x1 - x0) / W, 4), round((y1 - y0) / H, 4)],
        "aspect": round((x1 - x0) / max(1, (y1 - y0)), 4),
        "video_aspect": round(W / H, 4),
        "poster": encode_jpeg(poster),
        "poster_size": [OUT_W, OUT_H],
        "lines": [[index[a], index[b]] for a, b in P.SKELETON],
        "highlight": [index[side.shoulder], index[side.elbow], index[side.wrist]],  # 持拍臂
        "wrist": index[side.wrist],
        "frames": track,
        "trail": trail,
        "phases": [
            {"phase": "引拍", "t": round(times[hit.backswing], 4)},
            {"phase": "击球", "t": round(times[hit.contact], 4)},
            {"phase": "随挥", "t": round(times[hit.follow], 4)},
        ],
        # 击球瞬间显示的标注：持拍手腕“击球点”在点上方，角度类在关节下方
        "labels": [{"text": "击球点", "joint": index[side.wrist], "place": "above"}]
                  + [{"text": text, "joint": index[j], "place": "below"} for j, text in contact_labels],
    }
