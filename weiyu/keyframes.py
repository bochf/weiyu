"""关键帧：每拍引拍/击球/随挥三张，围绕人物裁切成竖图。

报告默认用动作片段回放（见 clips.py）；浏览器放不了用户的视频格式时，网页退回显示这三张关键帧。
图片本身不画任何东西；骨架和中文标注以坐标形式返回，由网页用 SVG 叠加，
这样服务端不需要中文字体，放大查看时线条也清晰。
"""

from __future__ import annotations

import base64

import cv2
import numpy as np

from . import pose as P
from .body import Body
from .strokes import Hit

OUT_W, OUT_H = 360, 480  # 3:4 竖图
JPEG_QUALITY = 82


def crop_box(body: Body, frames: list[int], robust: bool = False) -> tuple[int, int, int, int]:
    """围绕这些帧里的人物取一个 3:4 的裁切框（像素，半开区间），尽量不超出画面。

    robust=True 时用 2%–98% 分位代替最小/最大值，避免个别帧被模型猜错的关节把框撑大。
    """
    pts = []
    for t in frames:
        p = body.track.xy[t, P.DRAWN_POINTS]
        pts.append(p[np.isfinite(p).all(axis=1)])
    pts = np.concatenate(pts) if pts else np.zeros((0, 2))
    W, H = body.width, body.height
    if len(pts) == 0:
        return 0, 0, W, H
    if robust and len(pts) >= 20:
        x0, y0 = np.percentile(pts, 2, axis=0)
        x1, y1 = np.percentile(pts, 98, axis=0)
    else:
        x0, y0 = pts.min(axis=0)
        x1, y1 = pts.max(axis=0)
    torso = np.nanmedian(body.torso[frames]) if np.isfinite(body.torso[frames]).any() else (y1 - y0) / 3
    # 上方多留出球拍的位置，四周留边
    x0 -= 0.5 * torso; x1 += 0.5 * torso
    y0 -= 0.8 * torso; y1 += 0.3 * torso
    # 扩成 3:4
    cw, ch = x1 - x0, y1 - y0
    if cw / ch < OUT_W / OUT_H:
        cx = (x0 + x1) / 2; cw = ch * OUT_W / OUT_H; x0, x1 = cx - cw / 2, cx + cw / 2
    else:
        cy = (y0 + y1) / 2; ch = cw * OUT_H / OUT_W; y0, y1 = cy - ch / 2, cy + ch / 2
    # 比画面还宽时缩到画面宽度：保留上方举起的手臂，必要时裁掉脚下，避免出现黑边
    if x1 - x0 > W:
        cx = (x0 + x1) / 2
        cw = W; ch = cw * OUT_H / OUT_W
        x0, x1 = cx - cw / 2, cx + cw / 2
        y1 = y0 + ch
    if y1 - y0 > H:
        cy = (y0 + y1) / 2
        ch = H; cw = ch * OUT_W / OUT_H
        y0, y1 = 0, H
        cx = (x0 + x1) / 2; x0, x1 = cx - cw / 2, cx + cw / 2
    # 平移回画面内
    if x0 < 0: x1 -= x0; x0 = 0
    if x1 > W: x0 -= x1 - W; x1 = W
    if y0 < 0: y1 -= y0; y0 = 0
    if y1 > H: y0 -= y1 - H; y1 = H
    return int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))


def crop_image(img: np.ndarray, box: tuple[int, int, int, int], W: int, H: int) -> np.ndarray:
    """按裁切框取图并缩放到 OUT_W×OUT_H；框超出画面的部分补黑。"""
    x0, y0, x1, y1 = box
    canvas = np.zeros((y1 - y0, x1 - x0, 3), dtype=np.uint8)
    ax0, ay0 = max(0, x0), max(0, y0)
    ax1, ay1 = min(W, x1), min(H, y1)
    canvas[ay0 - y0:ay1 - y0, ax0 - x0:ax1 - x0] = img[ay0:ay1, ax0:ax1]
    return cv2.resize(canvas, (OUT_W, OUT_H), interpolation=cv2.INTER_AREA)


def encode_jpeg(img: np.ndarray) -> str:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def build(body: Body, video, hit: Hit, technique: str,
          contact_labels: list[tuple[int, str]]) -> list[dict]:
    """contact_labels: [(关节索引, 文字)]，标在击球帧上。"""
    w = hit.side.wrist
    back_ok = body.track.vis[hit.backswing, w] >= 0.5 and body.in_frame(hit.backswing, w)
    back_joint = w if back_ok else hit.side.elbow
    phases = [("引拍", hit.backswing, [(back_joint, "引拍")]),
              ("击球", hit.contact, [(hit.side.wrist, "击球点")] + contact_labels),
              ("随挥", hit.follow, [(hit.side.wrist, "随挥")])]
    x0, y0, x1, y1 = crop_box(body, [t for _, t, _ in phases])
    sx, sy = OUT_W / max(1, x1 - x0), OUT_H / max(1, y1 - y0)
    out = []
    for name, t, labels in phases:
        small = crop_image(video.frame(t), (x0, y0, x1, y1), body.width, body.height)

        def tr(j):
            p = body.track.xy[t, j]
            if not np.isfinite(p).all():
                return None
            return [round(float((p[0] - x0) * sx), 1), round(float((p[1] - y0) * sy), 1)]

        points = {str(j): tr(j) for j in P.DRAWN_POINTS}
        lines = [[str(a), str(b)] for a, b in P.SKELETON]
        side_js = {hit.side.shoulder, hit.side.elbow, hit.side.wrist}
        out.append({
            "phase": name,
            "time": round(video.times[t], 2),
            "image": encode_jpeg(small),
            "width": OUT_W, "height": OUT_H,
            "points": points,
            "lines": lines,
            "highlight": [str(j) for j in side_js],  # 持拍臂用强调色
            # 持拍手腕的阶段标注放在点上方，角度类标注放在关节下方，避免互相遮挡
            "labels": [{"text": text, "at": tr(j), "place": "above" if j == w else "below"}
                       for j, text in labels if tr(j) is not None],
        })
    return out
