"""逐拍技术指标：数值 → 分数 → 一句带数值的说明 → 针对性建议。

所有指标都来自姿态关键点，不检测球拍和球：击球点用持拍手腕代替。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import pose as P
from .body import Body
from .strokes import Hit

NOMINAL_TORSO_M = 0.5  # 成年人肩中点到髋中点约 0.45–0.55 m，用来把“躯干长/秒”换算成 m/s


@dataclass
class Metric:
    key: str
    name: str
    value: float        # 原始数值（单位见 unit）
    unit: str
    display: str        # 给人看的数值，如 "158°"
    score: int          # 0–100
    text: str           # 一句带具体数值的说明
    advice: str | None  # 分数偏低时的改进建议（带数值）；达标为 None

    @property
    def level(self) -> str:
        return "good" if self.score >= 80 else ("ok" if self.score >= 60 else "poor")

    def to_dict(self) -> dict:
        return {"key": self.key, "name": self.name, "value": _r(self.value), "unit": self.unit,
                "display": self.display, "score": self.score, "level": self.level, "text": self.text}


def _r(x: float, nd: int = 3):
    return None if x is None or not np.isfinite(x) else round(float(x), nd)


def curve(x: float, pts: list[tuple[float, float]]) -> int:
    """分段线性打分，pts 按 x 升序；两端取端点分数。"""
    if not np.isfinite(x):
        return 0
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return int(round(float(np.interp(x, xs, ys))))


ADVICE_BELOW = 75  # 低于这个分数给出建议


# ---------- 基础测量 ----------

def _contact_height(body: Body, hit: Hit) -> tuple[float, str]:
    """击球瞬间手腕高出（持拍侧）肩部的距离占臂长的比例。手臂伸直举过头顶约为 1.0。"""
    t, s = hit.contact, hit.side
    arm = body.arm_length(s)
    ratio = (body.xy[t, s.shoulder, 1] - body.xy[t, s.wrist, 1]) / arm
    nose_y = body.xy[t, P.NOSE, 1]
    head_gap = body.shoulder_mid[t, 1] - nose_y          # 肩到鼻的竖直距离
    head_top = nose_y - 0.6 * head_gap                   # 头顶的粗略位置
    wy = body.xy[t, s.wrist, 1]
    where = "头顶上方" if wy < head_top - 0.1 * head_gap else ("大约与头顶齐平" if wy < nose_y else "低于头顶")
    return float(ratio), where


def forward_sign(body: Body, hit: Hit) -> int:
    """身体“前方”在画面里是向左（-1）还是向右（+1）。

    用挥拍方向判断：引拍时手腕在身后，击球时在身前，引拍→击球的水平位移就指向前方。
    位移太小（比如正对或背对镜头）时返回 0，表示无法判断前后。
    """
    w = hit.side.wrist
    dx = (body.xy[hit.contact, w, 0] - body.xy[hit.backswing, w, 0]) / body.torso[hit.contact]
    if not np.isfinite(dx) or abs(dx) < 0.2:
        return 0
    return 1 if dx > 0 else -1


def _front_offset(body: Body, hit: Hit, sign: int) -> float:
    """击球点在肩部中点前方的水平距离（躯干长），负数表示在身后。"""
    t = hit.contact
    return float((body.xy[t, hit.side.wrist, 0] - body.shoulder_mid[t, 0]) * sign / body.torso[t])


def _tilt_deg(body: Body, t: int, sign: int) -> float:
    """髋→肩连线偏离画面竖直方向的角度（度），向身体前方为正。"""
    v = body.shoulder_mid[t] - body.hip_mid[t]
    return float(np.degrees(np.arctan2(v[0] * sign, -v[1])))


def _speed(hit: Hit) -> tuple[float, float]:
    """挥拍速度：手腕峰值速度（躯干长/秒）和按躯干 0.5 m 换算的 m/s。"""
    return hit.peak_speed, hit.peak_speed * NOMINAL_TORSO_M


# ---------- 各指标 ----------

def m_height_overhead(body: Body, hit: Hit, technique: str) -> Metric:
    ratio, where = _contact_height(body, hit)
    pct = ratio * 100
    score = curve(ratio, [(0.15, 25), (0.45, 60), (0.7, 85), (0.85, 100)])
    text = f"击球瞬间手腕高出肩部 {pct:.0f}% 臂长，{where}（手臂伸直举过头顶约为 100%）。"
    advice = None
    if score < ADVICE_BELOW:
        aim = {"clear": "高点击球是高远球打得远的前提",
               "smash": "击球点越高，杀球下压角度越大",
               "backhand": "反手高远球本来就难打远，击球点一低球更容易半场"}[technique]
        advice = (f"击球点偏低：手腕只高出肩部 {pct:.0f}% 臂长，建议提高到 80% 以上。"
                  f"{aim}；提前启动、侧身后撤到球的后下方，挥拍时手臂向上充分伸展，在最高点击球。")
    return Metric("height", "击球点高度", ratio, "arm_ratio", f"{pct:.0f}%", score, text, advice)


def m_elbow(body: Body, hit: Hit, technique: str) -> Metric:
    s = hit.side
    ang = body.angle(hit.contact, s.shoulder, s.elbow, s.wrist)
    if technique == "serve":
        score = curve(ang, [(80, 35), (110, 60), (135, 90), (150, 100)])
        ideal = "130° 以上"
    elif technique == "backhand":
        score = curve(ang, [(90, 30), (120, 55), (140, 80), (155, 100)])
        ideal = "150° 以上"
    else:
        score = curve(ang, [(90, 30), (120, 55), (145, 80), (160, 95), (170, 100)])
        ideal = "155° 以上（接近伸直）"
    text = f"击球瞬间持拍臂肘角 {ang:.0f}°，理想为 {ideal}。"
    advice = None
    if score < ADVICE_BELOW:
        if technique == "backhand":
            advice = (f"反手击球时肘角只有 {ang:.0f}°，手臂还弯着就击球了。建议击球瞬间以肘为轴把前臂向上甩直，"
                      "肘角到 150° 以上，配合前臂外旋和手腕闪动发力。")
        elif technique == "serve":
            advice = (f"发球击球时肘角 {ang:.0f}°，手臂收得太紧。建议击球时前臂自然伸出到 130° 以上，"
                      "用前臂内旋和手腕发力把球向前上方送出，而不是只靠屈肘甩拍。")
        else:
            advice = (f"击球时肘角只有 {ang:.0f}°，手臂没有伸直就击球了。建议在肘角 155° 以上击球："
                      "引拍后先抬肘，挥拍时肘部领先、前臂向上甩出，在手臂接近伸直的最高点击球。")
    return Metric("elbow", "击球瞬间肘角", ang, "deg", f"{ang:.0f}°", score, text, advice)


def m_knee(body: Body, hit: Hit, technique: str) -> Metric:
    s = hit.side
    ang = body.angle(hit.contact, s.hip, s.knee, s.ankle)
    score = curve(ang, [(100, 35), (125, 60), (145, 85), (160, 100)])
    side_cn = "右" if s.name == "right" else "左"
    text = f"击球瞬间{side_cn}腿膝角 {ang:.0f}°，蹬地伸展充分时约 150° 以上。"
    advice = None
    if score < ADVICE_BELOW:
        advice = (f"击球时{side_cn}腿膝角 {ang:.0f}°，腿还处在弯曲状态，下肢力量没有传上来。"
                  "建议引拍时后脚屈膝蓄力，挥拍同时后脚蹬地、膝部伸展到 150° 左右，带动转髋转体。")
    return Metric("knee", "击球瞬间膝角", ang, "deg", f"{ang:.0f}°", score, text, advice)


def m_follow_overhead(body: Body, hit: Hit, technique: str) -> Metric:
    """随挥完整度：击球后 1 秒内手腕下放的幅度，占“击球点到髋部”距离的比例。"""
    s, t, f = hit.side, hit.contact, hit.follow
    y0 = body.xy[t, s.wrist, 1]
    y1 = body.xy[f, s.wrist, 1]
    hip = body.hip_mid[f, 1]
    ratio = (y1 - y0) / max(hip - y0, 1e-6)
    passed = y1 >= hip
    score = curve(ratio, [(0.3, 30), (0.6, 60), (0.85, 85), (1.0, 100)])
    if passed:
        text = f"击球后 {(f - t) / body.fps:.2f} 秒手腕下放过髋，随挥完整（下放幅度为击球点到髋部距离的 {ratio * 100:.0f}%）。"
    else:
        text = f"击球后手腕只下放到击球点到髋部距离的 {ratio * 100:.0f}%，没有过髋。"
    advice = None
    if score < ADVICE_BELOW:
        advice = (f"随挥不完整：手腕只下放了击球点到髋部距离的 {ratio * 100:.0f}%。"
                  "击球后不要急停或马上收拍，让球拍顺势向身体对侧下方挥到髋部以下，"
                  "既能把力量送足，也能减少肩肘负担。")
    return Metric("follow", "随挥完整度", ratio, "ratio", f"{ratio * 100:.0f}%", score, text, advice)


def m_speed(body: Body, hit: Hit, technique: str) -> Metric:
    v_t, v_m = _speed(hit)
    pts = {
        "clear": [(4, 30), (8, 60), (12, 85), (16, 100)],
        "smash": [(5, 30), (10, 60), (15, 85), (20, 100)],
        "serve": [(3, 30), (6, 60), (9, 85), (12, 100)],
        "backhand": [(3, 30), (6, 60), (9, 85), (12, 100)],
    }[technique]
    score = curve(v_t, pts)
    fps_note = "；视频帧率较低，实际速度可能更快" if body.fps < 40 else ""
    text = f"手腕峰值速度约 {v_m:.1f} m/s（画面内估算，按躯干长 0.5 m 换算{fps_note}）。"
    advice = None
    if score < ADVICE_BELOW:
        good_m = pts[2][0] * NOMINAL_TORSO_M
        if technique == "smash":
            tip = "杀球要靠蹬地、转体、大臂带小臂、前臂内旋的连贯鞭打，击球前握拍放松、击球瞬间再握紧"
        elif technique == "serve":
            tip = "发球时以肩为轴由后向前下方加速挥拍，击球瞬间前臂内旋、手指握紧，把加速留到最后"
        elif technique == "backhand":
            tip = "反手主要靠前臂外旋加手腕闪动的爆发力：握拍放松，拇指顶住拍柄宽面，击球瞬间突然握紧、短促发力"
        else:
            tip = "挥拍从慢到快，击球前一刻才发力，配合转体和前臂内旋把拍头甩出去"
        advice = f"挥拍速度偏慢：手腕峰值约 {v_m:.1f} m/s，目标 {good_m:.0f} m/s 以上。{tip}。"
    return Metric("speed", "挥拍速度", v_m, "m/s", f"{v_m:.1f} m/s", score, text, advice)


def m_front(body: Body, hit: Hit, technique: str) -> Metric:
    sign = forward_sign(body, hit)
    if sign == 0:
        return _unmeasurable("front", "击球点前后位置")
    rel = _front_offset(body, hit, sign)
    cm = rel * NOMINAL_TORSO_M * 100
    score = curve(rel, [(-0.4, 25), (0.0, 55), (0.3, 80), (0.6, 100)])
    pos = f"肩部前方约 {cm:.0f} cm" if rel >= 0 else f"肩部后方约 {-cm:.0f} cm"
    text = f"击球点在{pos}，杀球时在身体前方击球更利于下压（建议 15 cm 以上）。"
    advice = None
    if score < ADVICE_BELOW:
        advice = (f"击球点在{pos}，偏靠后，球容易打平、压不下去。"
                  "建议步法再快半步，让球落在身体前上方（肩前 15–30 cm）时击球，手腕向前下方压。")
    disp = f"肩前 {cm:.0f} cm" if cm >= 0 else f"肩后 {-cm:.0f} cm"
    return Metric("front", "击球点前后位置", cm, "cm", disp, score, text, advice)


def m_lean(body: Body, hit: Hit, technique: str) -> Metric:
    sign = forward_sign(body, hit)
    if sign == 0:
        return _unmeasurable("lean", "躯干前倾角度")
    t = hit.contact
    deg = _tilt_deg(body, t, sign)
    s, e = body.seg_bounds(t)
    after = [_tilt_deg(body, k, sign) for k in range(t, min(e, t + body.frames(0.3) + 1))]
    later = max(after) if after else deg
    score = curve(deg, [(-30, 25), (-15, 45), (0, 65), (10, 90), (15, 100), (35, 100), (50, 75)])
    now = f"前倾约 {deg:.0f}°" if deg >= 0 else f"后仰约 {-deg:.0f}°"
    then = f"前倾 {later:.0f}°" if later >= 0 else f"后仰 {-later:.0f}°"
    text = f"击球瞬间躯干{now}，击球后 0.3 秒内到{then}；杀球击球时前倾 10–35° 最利于压球。"
    advice = None
    if score < ADVICE_BELOW:
        if deg > 35:
            advice = (f"击球时躯干前倾 {deg:.0f}°，弯腰过多，击球点会跟着降低。"
                      "建议上体保持在前倾 10–35°，用收腹和转体发力，而不是弯腰去够球。")
        else:
            advice = (f"击球时躯干{now}，身体重心还在后面，杀球压不下去。"
                      "建议击球前侧身、击球瞬间收腹，上体向前下方压到前倾 10° 以上，让身体重量随挥拍一起向前。")
    disp = f"前倾 {deg:.0f}°" if deg >= 0 else f"后仰 {-deg:.0f}°"
    return Metric("lean", "躯干前倾角度", deg, "deg", disp, score, text, advice)


def _unmeasurable(key: str, name: str) -> Metric:
    """正对/背对镜头时分不清前后，这项不出分，报告里说明原因。"""
    return Metric(key, name, float("nan"), "", "—", 0,
                  f"{name}：这一拍挥拍方向与镜头几乎平行，画面里分不清身体前后，未计算（请用侧后方 45° 机位拍摄）。",
                  None)


def m_height_serve(body: Body, hit: Hit, technique: str) -> Metric:
    """下手发球击球点：手腕相对髋线的高度（躯干长），腰部附近最佳。"""
    t, s = hit.contact, hit.side
    rel = (body.hip_mid[t, 1] - body.xy[t, s.wrist, 1]) / body.torso[t]  # 高于髋为正
    cm = rel * NOMINAL_TORSO_M * 100
    score = curve(rel, [(-0.9, 35), (-0.5, 65), (-0.25, 100), (0.35, 100), (0.6, 60), (1.0, 30)])
    pos = f"高于髋部约 {cm:.0f} cm" if cm >= 0 else f"低于髋部约 {-cm:.0f} cm"
    if rel > 0.35:
        where = f"{pos}，已在腰部以上"
    elif rel < -0.25:
        where = f"{pos}，偏低"
    else:
        where = f"{pos}，在腰髋附近"
    text = f"击球瞬间手腕{where}；正手发高远球在腰髋附近（髋下约 12 cm 到髋上约 17 cm）击球最合适。"
    advice = None
    if score < ADVICE_BELOW:
        if rel > 0.35:
            advice = (f"发球击球点偏高：手腕高于髋部约 {cm:.0f} cm。规则要求发球时整个球在击球瞬间"
                      "低于 1.15 米，击球点太高容易被判违例；建议放球再低一点，在腰部附近击球。")
        else:
            advice = (f"发球击球点偏低：手腕在髋部以下约 {-cm:.0f} cm，拍面来不及向上，球容易发不远、不够高。"
                      "建议放球位置稍高、稍靠前，在腰髋附近迎球击打。")
    disp = f"髋上 {cm:.0f} cm" if cm >= 0 else f"髋下 {-cm:.0f} cm"
    return Metric("height", "击球点高度", rel, "torso", disp, score, text, advice)


def m_follow_serve(body: Body, hit: Hit, technique: str) -> Metric:
    """随挥上送：击球后手腕最高点相对肩部的高度（躯干长）。"""
    f, s = hit.follow, hit.side
    rel = (body.shoulder_mid[f, 1] - body.xy[f, s.wrist, 1]) / body.torso[f]
    nose_y = body.xy[f, P.NOSE, 1]
    over_head = body.xy[f, s.wrist, 1] < nose_y
    score = curve(rel, [(-0.5, 30), (0.0, 60), (0.3, 85), (0.5, 100)])
    cm = rel * NOMINAL_TORSO_M * 100
    if over_head:
        text = f"击球后球拍上送，手腕最高到头部以上（高出肩部约 {cm:.0f} cm），上送充分。"
    elif rel >= 0:
        text = f"击球后手腕上送到高出肩部约 {cm:.0f} cm，还没到头部高度。"
    else:
        text = f"击球后手腕最高只到肩部以下约 {-cm:.0f} cm，上送不足。"
    advice = None
    if score < ADVICE_BELOW:
        advice = (f"发球上送不充分：手腕最高只到肩部{'以上' if rel >= 0 else '以下'}约 {abs(cm):.0f} cm。"
                  "高远球需要把球向前上方“送”出去，击球后顺势把球拍挥到头部以上、对侧肩前方。")
    disp = f"肩上 {cm:.0f} cm" if cm >= 0 else f"肩下 {-cm:.0f} cm"
    return Metric("follow", "随挥上送", rel, "torso", disp, score, text, advice)


def m_elbow_lead(body: Body, hit: Hit, technique: str) -> Metric:
    """引拍抬肘：击球前 0.05–0.5 秒内持拍肘抬到的最高位置，相对肩线（躯干长）。
    反手高远球讲究“肘关节领先”：转身背对球网后先把肘抬到肩以上、肘尖指向来球，再以肘为轴甩前臂。"""
    s, t = hit.side, hit.contact
    seg_s, _ = body.seg_bounds(t)
    a = max(seg_s, t - body.frames(0.5))
    b = max(a + 1, t - body.frames(0.05) + 1)
    lift = (body.shoulder_mid[a:b, 1] - body.xy[a:b, s.elbow, 1]) / body.torso[a:b]
    if not np.isfinite(lift).any():
        return _unmeasurable("elbow_lead", "引拍抬肘")
    rel = float(np.nanmax(lift))
    cm = rel * NOMINAL_TORSO_M * 100
    score = curve(rel, [(-0.3, 30), (0.0, 60), (0.2, 85), (0.35, 100)])
    pos = f"肩部以上约 {cm:.0f} cm" if rel >= 0 else f"肩部以下约 {-cm:.0f} cm"
    text = f"击球前持拍肘最高抬到{pos}；反手高远球要求抬肘、肘关节领先（肩上 15 cm 以上为好）。"
    advice = None
    if score < ADVICE_BELOW:
        advice = (f"引拍抬肘不够：击球前肘部最高只到{pos}。反手高远球要先转身背对球网，"
                  "把持拍肘抬到肩部以上、肘尖指向来球，再以肘为轴向上甩前臂；肘抬不起来，前臂就甩不开，球打不远。")
    disp = f"肩上 {cm:.0f} cm" if cm >= 0 else f"肩下 {-cm:.0f} cm"
    return Metric("elbow_lead", "引拍抬肘", rel, "torso", disp, score, text, advice)


TECHNIQUE_METRICS = {
    "clear": [m_height_overhead, m_elbow, m_knee, m_follow_overhead],
    "smash": [m_height_overhead, m_front, m_speed, m_lean, m_follow_overhead],
    "serve": [m_height_serve, m_elbow, m_speed, m_follow_serve],
    "backhand": [m_height_overhead, m_elbow, m_speed, m_elbow_lead],
}


def compute(body: Body, hit: Hit, technique: str) -> tuple[list[Metric], list[str]]:
    """返回 (可计算的指标, 无法计算的说明)。"""
    out, skipped = [], []
    for fn in TECHNIQUE_METRICS[technique]:
        m = fn(body, hit, technique)
        if np.isfinite(m.value):
            out.append(m)
        else:
            skipped.append(m.text)
    return out, skipped
