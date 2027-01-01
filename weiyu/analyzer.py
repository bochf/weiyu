"""分析流水线：视频 → 关键点 → 击球检出 → 逐拍指标 → 报告 JSON。"""

from __future__ import annotations

import logging
import time
from collections import Counter

import numpy as np

from . import clips, keyframes, pose
from .body import SIDES, Body
from .errors import AnalysisError
from .metrics import Metric, compute
from .strokes import detect
from .video import MAX_SECONDS, decode

log = logging.getLogger(__name__)

TECHNIQUES = {"clear": "高远球", "smash": "杀球", "serve": "正手发高远球", "backhand": "反手高远球"}
# 还没用真实视频校准过检出阈值和评分的技术，报告里会加一条提示
UNCALIBRATED = {"backhand"}
HANDS = {"right": "右手", "left": "左手"}
MIN_COVERAGE = 0.5

LIMITATIONS = [
    "击球瞬间是根据手腕轨迹推断的（头顶击球取手腕最高点，发球取上送加速段），可能与真实触球差 1–2 帧。",
    "没有检测球拍和羽毛球，击球点用持拍手腕的位置代替，实际拍面位置更高、更靠前。",
    "所有角度和位置都是在画面内二维测量的，受机位影响；请尽量用侧后方约 45°、与腰同高的机位，全身入镜。",
    "“击球点前后位置”和“躯干前倾”用挥拍方向判断身体朝向，正面或很低的机位下偏差较大。",
    "挥拍速度按躯干长 0.5 m 换算成 m/s，是估算值；30fps 及以下的视频会低估峰值速度。",
    "背对镜头（例如反手）时，模型有时会把左右手认反；按所选的手检不出时会自动改用另一只手并提示。",
]

REJECT_HINTS = {
    "出画": "击球时手臂或球拍出了画面。请离镜头远一点，保证头、脚和举起的球拍都在画面内。",
    "姿态不可靠": "人离镜头太近或被遮挡，骨架识别不稳定。请离远一点、全身入镜再拍。",
    "挥拍太慢": "手臂动作速度不像一次完整击球。请录制真实击球，而不是慢动作示范。",
    "手腕不够高": "没有找到手腕举过肩部的击球动作。请确认选择的技术和持拍手是否正确。",
    "没有随挥下放": "找到了举拍，但击球后没有随挥下放，可能视频在击球后就结束了。请多录 1 秒随挥。",
    "最低点不在腰髋附近": "没有找到在腰髋附近的下手击球。请确认选择的是正手发高远球、持拍手是否正确。",
    "上送幅度不够": "找到了下手挥拍，但球拍没有明显向上送出。请录制完整的发高远球动作（含上送）。",
}


def analyze(path: str, technique: str, hand: str) -> dict:
    if technique not in TECHNIQUES:
        raise AnalysisError("请选择技术动作：高远球、杀球、正手发高远球或反手高远球。", 400)
    if hand not in HANDS:
        raise AnalysisError("请选择持拍手：右手或左手。", 400)
    t0 = time.time()

    video = decode(path)
    track = pose.extract(video)
    if track.coverage < MIN_COVERAGE:
        raise AnalysisError(
            f"只有 {track.coverage * 100:.0f}% 的画面识别到了人。请保证画面里只有你一个人、全身入镜、光线充足后重新拍摄。")
    body = Body(track, video.fps, video.cuts, video.width, video.height)

    notes: list[str] = []
    hits, cands = detect(body, technique, SIDES[hand])
    hand_used = hand
    if not hits:
        other = "left" if hand == "right" else "right"
        hits_o, cands_o = detect(body, technique, SIDES[other])
        if hits_o:
            hits, hand_used = hits_o, other
            notes.append(f"按{HANDS[hand]}没有检出击球，但{HANDS[other]}检出了 {len(hits_o)} 拍，"
                         f"所以按{HANDS[other]}持拍分析。如果不对，请检查持拍手选择。")
    if not hits:
        reasons = Counter(c.reason for c in cands if not c.ok and c.reason != "手腕不够高")
        hint = REJECT_HINTS[reasons.most_common(1)[0][0]] if reasons else REJECT_HINTS[
            "最低点不在腰髋附近" if technique == "serve" else "手腕不够高"]
        raise AnalysisError(f"没有检出{TECHNIQUES[technique]}击球。{hint}")

    if technique in UNCALIBRATED:
        notes.append(f"{TECHNIQUES[technique]}是新加的，检出和评分还没用真实的{TECHNIQUES[technique]}视频校准过，"
                     "结果仅供参考；如果拍数或分数明显不对，请把视频发给作者。")
    if video.truncated:
        notes.append(f"视频超过 {MAX_SECONDS:.0f} 秒，只分析了前 {MAX_SECONDS:.0f} 秒。")
    if video.cuts:
        notes.append(f"视频里有 {len(video.cuts)} 处剪辑切换，已分段分析，不跨切换计算。")

    hit_reports = []
    all_metrics: list[tuple[int, Metric]] = []
    for k, hit in enumerate(hits, start=1):
        metrics, skipped = compute(body, hit, technique)
        score = int(round(np.mean([m.score for m in metrics]))) if metrics else 0
        all_metrics += [(k, m) for m in metrics]
        labels = _contact_labels(technique, hit, metrics)
        hit_reports.append({
            "index": k,
            "time": round(video.times[hit.contact], 2),
            "score": score,
            "metrics": [m.to_dict() for m in metrics],
            "skipped": skipped,
            "clip": clips.build(body, video, hit, labels),
            "keyframes": keyframes.build(body, video, hit, technique, labels),  # 浏览器放不了原视频时的备用
        })

    overall = int(round(np.mean([h["score"] for h in hit_reports])))
    elapsed = time.time() - t0
    log.info("analyzed %s/%s: %d hits, score %d, %.1fs", technique, hand_used, len(hits), overall, elapsed)
    return {
        "technique": technique,
        "technique_name": TECHNIQUES[technique],
        "hand": hand,
        "hand_used": hand_used,
        "hand_name": HANDS[hand_used],
        "overall_score": overall,
        "grade": _grade(overall),
        "hit_count": len(hits),
        "coverage": round(track.coverage, 4),
        "video": {
            "duration": round(video.source_duration, 2),
            "analyzed_seconds": round(video.duration, 2),
            "fps": round(video.fps, 2),
            "frames": video.n,
            "width": video.width, "height": video.height,
            "cuts": len(video.cuts),
        },
        "hits": hit_reports,
        "advice": _advice(all_metrics),
        "notes": notes,
        "limitations": LIMITATIONS,
        "elapsed": round(elapsed, 1),
    }


def _grade(score: int) -> str:
    if score >= 85:
        return "动作规范"
    if score >= 70:
        return "基本到位"
    if score >= 55:
        return "有明显改进空间"
    return "需要重点纠正"


def _contact_labels(technique: str, hit, metrics: list[Metric]) -> list[tuple[int, str]]:
    by = {m.key: m for m in metrics}
    s = hit.side
    labels = []
    if "elbow" in by:
        labels.append((s.elbow, f"肘角 {by['elbow'].display}"))
    if technique == "clear" and "knee" in by:
        labels.append((s.knee, f"膝角 {by['knee'].display}"))
    if technique == "smash" and "lean" in by:
        labels.append((s.hip, by["lean"].display))
    if technique == "backhand" and "elbow_lead" in by:
        labels.append((s.shoulder, f"抬肘 {by['elbow_lead'].display}"))
    if technique == "serve" and "height" in by:
        labels.append((s.hip, by["height"].display))
    return labels


def _advice(items: list[tuple[int, Metric]]) -> list[dict]:
    """每个低分指标一条建议；多拍都偏低时合并，并以最差的一拍为例。"""
    groups: dict[str, list[tuple[int, Metric]]] = {}
    for k, m in items:
        groups.setdefault(m.key, []).append((k, m))
    out = []
    for key, lst in groups.items():
        bad = [(k, m) for k, m in lst if m.advice]
        if not bad:
            continue
        worst_k, worst = min(bad, key=lambda x: x[1].score)
        if len(bad) > 1:
            values = "、".join(m.display for _, m in bad)
            prefix = f"{len(bad)} 拍都有这个问题（{values}），以第 {worst_k} 拍为例："
        else:
            prefix = ""
        out.append({"metric": worst.name, "key": key, "hits": [k for k, _ in bad],
                    "score": worst.score, "text": prefix + worst.advice})
    out.sort(key=lambda a: a["score"])
    if not out and items:
        k, m = min(items, key=lambda x: x[1].score)
        out.append({"metric": m.name, "key": m.key, "hits": [k], "score": m.score,
                    "text": f"各项指标都在 75 分以上，动作整体到位。相对最弱的是第 {k} 拍的{m.name}"
                            f"（{m.display}，{m.score} 分），可以作为下一步的练习重点。"})
    return out
