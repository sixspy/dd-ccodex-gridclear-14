"""gc_f14 争用失败测：抢「遥测顶替互斥」无锁双成。

键位 race_gc_f14_meter_imb 为争用段：两请求同时抢同一键。
只许一胜一败；败方记痕，正式考核栏禁写。
"""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

import gc14_common as G
from app import app
from db import init_db

KEY_PREFIX = "race_gc_f14_meter_imb"


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    init_db()
    yield


def _payload(pid: int) -> dict:
    return {
        "period_id": pid,
        "assessed_mwh": 40.0,
        "penalty_yuan": 3000,
        "telemetry_period_id": pid,
        "meter_id": "M-001",
    }


def test_lock_key_busy_loser_gets_409_without_formal_row():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)
    G.seed_telemetry(today, G.TODAY, energy_mwh=40.0, source="actual")
    G.lock_congestion(c, h, today)

    key = KEY_PREFIX + f":{today}"
    assert c.post("/api/locks/acquire", headers=h, json={"lock_key": key}).status_code == 200
    before = G.formal_count(today)
    r = c.post("/api/imbalance/assess_formal", headers=h, json=_payload(today))
    assert r.status_code == 409, r.text
    assert "遥测顶替互斥" in r.json()["detail"]
    assert G.formal_count(today) == before

    logs = c.get("/api/audit/logs", headers=h, params={"action": "争用失败"}).json()[
        "items"
    ]
    assert any(x["target"] == key for x in logs), "败方须记痕"

    # 占用者让位后，正常写口恢复
    assert c.post("/api/locks/release", headers=h, json={"lock_key": key}).status_code == 200
    ok = c.post("/api/imbalance/assess_formal", headers=h, json=_payload(today))
    assert ok.status_code == 200, ok.text
    assert G.formal_count(today) == before + 1


def test_concurrent_double_request_one_loses_without_double_write():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)
    G.seed_telemetry(today, G.TODAY, energy_mwh=40.0, source="actual")
    G.lock_congestion(c, h, today)
    before = G.formal_count(today)

    client = TestClient(app)
    two = threading.Barrier(2)
    responses: list = []

    def hit():
        two.wait()
        responses.append(
            client.post("/api/imbalance/assess_formal", headers=h, json=_payload(today))
        )

    threads = [threading.Thread(target=hit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(responses) == 2
    codes = sorted(r.status_code for r in responses)
    assert codes == [200, 409], codes  # 一胜一败，禁无锁双成
    rejects = [r for r in responses if r.status_code == 409]
    assert "遥测顶替互斥" in rejects[0].json()["detail"]
    # 考核表只增一行
    assert G.formal_count(today) == before + 1
    # 败方留痕
    logs = c.get("/api/audit/logs", headers=h, params={"action": "争用失败"}).json()[
        "items"
    ]
    assert [x for x in logs if x["target"].startswith(KEY_PREFIX)], "抢互斥败方须记痕"
    # 争用后不留残锁
    assert G.lock_rows(KEY_PREFIX) == []
