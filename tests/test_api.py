"""接口测试：分片上传、续传、口令、错误提示。"""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from conftest import VIDEOS


@pytest.fixture()
def client():
    from weiyu import server

    return TestClient(server.app)


def _upload(client, data: bytes, headers=None) -> str:
    cfg = client.get("/api/config").json()
    uid = client.post("/api/uploads", headers=headers).json()["upload_id"]
    step = cfg["chunk_bytes"]
    for off in range(0, len(data), step):
        r = client.put(f"/api/uploads/{uid}?offset={off}", content=data[off:off + step], headers=headers)
        assert r.status_code == 200, r.text
    return uid


def test_health_and_index(client):
    assert client.get("/api/health").json()["ok"] is True
    page = client.get("/")
    assert page.status_code == 200 and "微羽" in page.text
    assert client.get("/assets/logo-192.png").status_code == 200
    assert client.get("/app.js").status_code == 200


def test_full_flow_with_multiple_chunks(client):
    data = (VIDEOS / "杀球测试视频.mp4").read_bytes()
    assert len(data) > 1024 * 1024  # 1 MB 分片下至少 2 片
    uid = _upload(client, data)
    r = client.post("/api/analyze", json={"upload_id": uid, "technique": "smash", "hand": "right"})
    assert r.status_code == 200, r.text
    assert r.json()["hit_count"] == 1
    # 分析完即删除上传文件
    r2 = client.post("/api/analyze", json={"upload_id": uid, "technique": "smash", "hand": "right"})
    assert r2.status_code == 404 and "重新选择" in r2.json()["error"]


def test_wrong_offset_reports_received_bytes(client):
    uid = client.post("/api/uploads").json()["upload_id"]
    client.put(f"/api/uploads/{uid}?offset=0", content=b"x" * 10)
    r = client.put(f"/api/uploads/{uid}?offset=0", content=b"x" * 10)
    assert r.status_code == 409 and r.json()["received"] == 10


def test_bad_upload_id(client):
    r = client.put("/api/uploads/not-a-real-id?offset=0", content=b"x")
    assert r.status_code == 400
    r = client.post("/api/analyze", json={"upload_id": "nope", "technique": "clear"})
    assert r.status_code == 400 and "error" in r.json()


def test_not_a_video_gives_chinese_error(client):
    uid = _upload(client, b"this is not a video" * 100)
    r = client.post("/api/analyze", json={"upload_id": uid, "technique": "clear", "hand": "right"})
    assert r.status_code == 422
    assert "视频" in r.json()["error"]


def test_invalid_technique(client):
    uid = _upload(client, (VIDEOS / "正手发高远球测试视频.mp4").read_bytes())
    r = client.post("/api/analyze", json={"upload_id": uid, "technique": "drop", "hand": "right"})
    assert r.status_code == 400 and "反手高远球" in r.json()["error"]


def test_access_code(monkeypatch, client):
    from urllib.parse import quote

    from weiyu import server

    monkeypatch.setattr(server, "settings", dataclasses.replace(server.settings, access_code="羽毛球"))
    assert client.get("/api/config").json()["access_code_required"] is True
    r = client.post("/api/uploads")
    assert r.status_code == 401 and "口令" in r.json()["error"]
    r = client.post("/api/uploads", headers={"X-Access-Code": quote("乒乓球")})
    assert r.status_code == 401
    # 前端用 encodeURIComponent 发送，中文口令可用
    ok = client.post("/api/uploads", headers={"X-Access-Code": quote("羽毛球")})
    assert ok.status_code == 200


def test_rate_limit(monkeypatch, client):
    from weiyu import server

    monkeypatch.setattr(server, "settings", dataclasses.replace(server.settings, rate_limit_per_hour=1))
    monkeypatch.setattr(server, "_rate", server.defaultdict(server.deque))
    data = b"not a video"
    uid = _upload(client, data)
    client.post("/api/analyze", json={"upload_id": uid, "technique": "clear"}, headers={"X-Forwarded-For": "9.9.9.9"})
    uid = _upload(client, data)
    r = client.post("/api/analyze", json={"upload_id": uid, "technique": "clear"}, headers={"X-Forwarded-For": "9.9.9.9"})
    assert r.status_code == 429 and "上限" in r.json()["error"]
