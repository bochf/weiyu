"""MediaPipe Pose 关键点提取。

使用 mediapipe 0.10.21 的 solutions.pose（模型文件随 pip 包一起安装，
容器构建和运行时都不需要再联网下载模型）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import cv2
import mediapipe as mp
import numpy as np

from .video import DecodedVideo

log = logging.getLogger(__name__)

# MediaPipe Pose 33 点中本项目用到的索引
NOSE = 0
L_SHOULDER, R_SHOULDER = 11, 12
L_ELBOW, R_ELBOW = 13, 14
L_WRIST, R_WRIST = 15, 16
L_HIP, R_HIP = 23, 24
L_KNEE, R_KNEE = 25, 26
L_ANKLE, R_ANKLE = 27, 28

# 关键帧上画的骨架连线
SKELETON = [
    (L_SHOULDER, R_SHOULDER), (L_SHOULDER, L_ELBOW), (L_ELBOW, L_WRIST),
    (R_SHOULDER, R_ELBOW), (R_ELBOW, R_WRIST), (L_SHOULDER, L_HIP), (R_SHOULDER, R_HIP),
    (L_HIP, R_HIP), (L_HIP, L_KNEE), (L_KNEE, L_ANKLE), (R_HIP, R_KNEE), (R_KNEE, R_ANKLE),
]
DRAWN_POINTS = [NOSE, L_SHOULDER, R_SHOULDER, L_ELBOW, R_ELBOW, L_WRIST, R_WRIST,
                L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANKLE, R_ANKLE]


@dataclass
class PoseTrack:
    """逐帧关键点。未检出的帧为 NaN。"""
    xy: np.ndarray      # (N, 33, 2) 分析帧上的像素坐标
    vis: np.ndarray     # (N, 33) 可见度 0–1
    detected: np.ndarray  # (N,) bool

    @property
    def coverage(self) -> float:
        return float(self.detected.mean()) if len(self.detected) else 0.0


def extract(video: DecodedVideo) -> PoseTrack:
    n = video.n
    xy = np.full((n, 33, 2), np.nan)
    vis = np.zeros((n, 33))
    detected = np.zeros(n, dtype=bool)

    # 每个镜头单独建一个跟踪器：跨剪辑切换继续跟踪会把上一镜头的位置带过去
    bounds = [0] + list(video.cuts) + [n]
    for s, e in zip(bounds[:-1], bounds[1:]):
        with mp.solutions.pose.Pose(
            static_image_mode=False,
            model_complexity=1,
            smooth_landmarks=True,
            min_detection_confidence=0.5,
            min_tracking_confidence=0.5,
        ) as pose:
            for i in range(s, e):
                res = pose.process(cv2.cvtColor(video.frame(i), cv2.COLOR_BGR2RGB))
                if not res.pose_landmarks:
                    continue
                lm = res.pose_landmarks.landmark
                xy[i] = [(p.x * video.width, p.y * video.height) for p in lm]
                vis[i] = [p.visibility for p in lm]
                detected[i] = True
    log.info("pose: %d/%d frames detected", detected.sum(), n)
    return PoseTrack(xy=xy, vis=vis, detected=detected)
