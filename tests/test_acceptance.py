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
