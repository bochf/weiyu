"""需求说明第 7 节的验收标准：三段测试视频的检出拍数、覆盖率和报告内容。"""

import re

import pytest

from conftest import CASES


@pytest.mark.parametrize("tech", list(CASES))
def test_hit_count_matches_expectation(reports, tech):
    expected = CASES[tech][1]
    assert reports[tech]["hit_count"] == expected, (
        f"{tech}: 期望 {expected} 拍，检出 {reports[tech]['hit_count']} 拍"
    )


@pytest.mark.parametrize("tech", list(CASES))
def test_pose_coverage_near_full(reports, tech):
    assert reports[tech]["coverage"] >= 0.95


@pytest.mark.parametrize("tech", list(CASES))
def test_report_structure(reports, tech):
    r = reports[tech]
    assert 0 <= r["overall_score"] <= 100
    assert r["hand_used"] == "right"
    for h in r["hits"]:
        assert h["metrics"], "每拍都要有指标"
        for m in h["metrics"]:
            assert 0 <= m["score"] <= 100
            assert re.search(r"\d", m["text"]), f"说明必须带具体数值：{m['text']}"
        assert [k["phase"] for k in h["keyframes"]] == ["引拍", "击球", "随挥"]
        for k in h["keyframes"]:
            assert k["image"].startswith("data:image/jpeg;base64,")
            assert sum(p is not None for p in k["points"].values()) >= 8, "关键帧要有骨架关键点"
            assert k["labels"], "关键帧要有文字标注"
        t = [k["time"] for k in h["keyframes"]]
        assert t[0] <= t[1] <= t[2]


@pytest.mark.parametrize("tech", list(CASES))
def test_advice_is_tied_to_numbers(reports, tech):
    r = reports[tech]
    assert r["advice"]
    names = {m["name"] for h in r["hits"] for m in h["metrics"]}
    for a in r["advice"]:
        assert a["metric"] in names
        assert re.search(r"\d", a["text"]), f"建议必须带数值：{a['text']}"


EXPECTED_METRICS = {
    "clear": {"height", "elbow", "knee", "follow"},
    "smash": {"height", "front", "speed", "lean", "follow"},
    "serve": {"height", "elbow", "speed", "follow"},
}


@pytest.mark.parametrize("tech", list(CASES))
def test_metric_set_per_technique(reports, tech):
    for h in reports[tech]["hits"]:
        assert {m["key"] for m in h["metrics"]} == EXPECTED_METRICS[tech]


def test_spliced_clear_video_is_split_at_cut(reports):
    assert reports["clear"]["video"]["cuts"] == 1
    times = [h["time"] for h in reports["clear"]["hits"]]
    assert times[0] < 3.0 < times[1]  # 切换点在 3.0 秒，两段各一拍


def test_wrong_hand_falls_back_with_note():
    from weiyu.analyzer import analyze
    from conftest import VIDEOS

    r = analyze(str(VIDEOS / "高远球测试视频.mp4"), "clear", "left")
    assert r["hand_used"] == "right"
    assert r["hit_count"] == 2
    assert any("右手" in n for n in r["notes"])


@pytest.mark.parametrize("tech", list(CASES))
def test_replay_clip(reports, tech):
    """每拍的回放片段：包含引拍到随挥、时间有序、关键点已归一化、裁切框在画面内。"""
    for h in reports[tech]["hits"]:
        c = h["clip"]
        phase_t = [p["t"] for p in c["phases"]]
        assert [p["phase"] for p in c["phases"]] == ["引拍", "击球", "随挥"]
        assert c["start"] <= phase_t[0] <= phase_t[1] <= phase_t[2] <= c["end"]
        assert abs(c["contact"] - h["time"]) < 0.01
        times = [f[0] for f in c["frames"]]
        assert times == sorted(times) and len(times) >= 10
        assert times[0] == c["start"]
        assert len(c["trail"]) == len(c["frames"])
        for _, pts in c["frames"]:
            assert len(pts) == 13
            for p in pts:
                if p is not None:
                    assert -0.5 <= p[0] <= 1.5 and -0.5 <= p[1] <= 1.5
        x, y, w, hgt = c["crop"]
        assert 0 <= x and 0 <= y and x + w <= 1.001 and y + hgt <= 1.001
        assert abs(c["aspect"] - 0.75) < 0.02
        assert c["poster"].startswith("data:image/jpeg;base64,")
        assert any(l["text"] == "击球点" for l in c["labels"])


def test_clip_does_not_cross_the_splice(reports):
    """高远球测试视频在 3.0 秒处拼接：第一拍的片段必须在切换前结束，第二拍在切换后开始。"""
    first, second = reports["clear"]["hits"]
    assert first["clip"]["end"] <= 3.0
    assert second["clip"]["start"] >= 3.0


def test_smash_closeup_rejected_by_independent_checks():
    """杀球视频后段球员走近低机位、又举了一次拍，手臂出画。这些候选必须至少被两条互相独立的
    条件拒绝（躯干比例、前后几帧持拍臂是否贴近画面边缘、随挥下放幅度），不能只靠一个阈值——
    否则换一台 CPU、模型输出略有差异时就可能多检一拍（曾在 GitHub Actions 上出现）。"""
    from weiyu.body import SIDES, TORSO_RATIO_RANGE, Body
    from weiyu.pose import extract
    from weiyu.strokes import (FRAME_HALF, FRAME_MARGIN, OH_MIN_DROP, OH_MIN_LIFT,
                               overhead_candidates)
    from weiyu.video import decode
    from conftest import VIDEOS

    v = decode(str(VIDEOS / "杀球测试视频.mp4"))
    body = Body(extract(v), v.fps, v.cuts, v.width, v.height)
    side = SIDES["right"]
    risky = [c for c in overhead_candidates(body, side)
             if not c.ok and c.t / v.fps > 3.5 and c.features["lift"] >= OH_MIN_LIFT]
    assert risky, "测试前提：后段应当有手腕举过肩的候选"
    for c in risky:
        t = c.t
        failed = [
            not (TORSO_RATIO_RANGE[0] <= body.torso_ratio[t] <= TORSO_RATIO_RANGE[1]),
            c.features["drop"] < OH_MIN_DROP,
            not body.in_frame_around(t, [side.wrist, side.elbow], FRAME_HALF, FRAME_HALF, FRAME_MARGIN),
        ]
        assert sum(failed) >= 2, f"第 {t} 帧只被 {sum(failed)} 条条件拒绝"


def test_backhand_pipeline_runs_and_is_flagged_uncalibrated():
    """反手高远球：还没有真实的反手测试视频，这里只验证整条流水线能跑通、指标齐全、
    报告里提示“未校准”。有了反手视频后，在 CASES 里加一条拍数验收。"""
    from weiyu.analyzer import analyze
    from conftest import VIDEOS

    r = analyze(str(VIDEOS / "高远球测试视频.mp4"), "backhand", "right")
    assert r["technique_name"] == "反手高远球"
    assert any("校准" in n for n in r["notes"])
    for h in r["hits"]:
        assert {m["key"] for m in h["metrics"]} == {"height", "elbow", "speed", "elbow_lead"}
        lead = next(m for m in h["metrics"] if m["key"] == "elbow_lead")
        assert re.search(r"\d", lead["text"])
        assert any(l["text"].startswith("抬肘") for l in h["clip"]["labels"])


def test_backhand_thresholds_do_not_add_false_hits(reports):
    """反手放宽了速度和随挥门槛；杀球视频里走近镜头的假动作仍不能被算成一拍。"""
    from weiyu.analyzer import analyze
    from conftest import VIDEOS

    r = analyze(str(VIDEOS / "杀球测试视频.mp4"), "backhand", "right")
    assert r["hit_count"] == 1
