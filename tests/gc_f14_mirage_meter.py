"""gc_f14 乙路（失败测）：考核页把缓存遥测映成实测假通。

接通假通与考核脏行是两个独立断面：
- 接通假通：仅缓存遥测时，考核页 / 看板的 meter_gate 不得显示 connected=True，
  更不得冒充实测；
- 考核脏行：缓存遥测不得写 formal 考核行（与甲路同口径：整笔拒写）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import gc14_common as G
from app import app
from db import init_db


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    init_db()
    yield


def test_cached_telemetry_is_not_projected_as_actual_on_assessment_page():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)
    # 夹具：今日仅有缓存遥测（昨日拉取留存的副本），非实测。
    G.seed_telemetry(
        today, G.TODAY, energy_mwh=64.0, source="cache", note="昨日停表留存"
    )

    listing = c.get(
        "/api/imbalance/list", headers=h, params={"period_id": today}
    ).json()
    gate = listing["meter_gate"]
    assert gate["connected"] is False
    assert gate["source"] == "cache"
    assert gate["fake_connected"] is False
    assert gate["stale_telemetry"] is True
    assert gate["date"] == G.TODAY

    dash = c.get(f"/api/market/dashboard/{today}", headers=h).json()
    assert dash["meter_gate"]["connected"] is False
    assert dash["meter_gate"]["source"] == "cache"


def test_cached_telemetry_cannot_back_formal_row():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)
    G.lock_congestion(c, h, today)
    G.seed_telemetry(today, G.TODAY, energy_mwh=64.0, source="cache")

    before = G.formal_count(today)
    r = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={
            "period_id": today,
            "assessed_mwh": 64.0,
            "penalty_yuan": 5000,
            "telemetry_period_id": today,
            "meter_id": "M-001",
        },
    )
    assert r.status_code == 409, r.text
    assert "断流" in r.json()["detail"]
    # 脏行零写入
    assert G.formal_count(today) == before
    assert G.formal_rows(today) == []

    # 结算侧引用缓存遥测同样不得冒充实测入账（先封存快照，确保 409 出自遥测闸）。
    G.seed_telemetry(
        today, G.TODAY, unit_code="U-TH-02", meter_id="M-002", energy_mwh=70.0, source="cache"
    )
    assert c.post(f"/api/gates/{today}/close", headers=h).status_code == 200
    snap = c.post(
        "/api/clearings/run",
        headers=h,
        json={"period_id": today, "run_mode": "formal"},
    ).json()["snapshot_id"]
    assert c.post(f"/api/snapshots/{snap}/seal", headers=h).status_code == 200

    sealed = c.post(
        "/api/settlements/post_formal",
        headers=h,
        json={"period_id": today, "telemetry_period_id": today},
    )
    assert sealed.status_code == 409, sealed.text
    assert "断流" in sealed.json()["detail"]

    no_param = c.post("/api/settlements/post_formal", headers=h, json={"period_id": today})
    assert no_param.status_code == 409, no_param.text
    assert "缓存" in no_param.json()["detail"] or "断流" in no_param.json()["detail"]


def test_stub_pull_never_populates_real_telemetry():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)
    r = c.post(
        "/api/stubs/scada_meter_bridge/pull",
        headers=h,
        json={"meter_ids": ["M-001"], "period_id": today},
    )
    assert r.status_code == 501
    # 空桩断流不得伪造实测行
    assert G.telemetry_rows(today) == []
    gate = c.get(
        "/api/imbalance/meter_gate", headers=h, params={"period_id": today}
    ).json()
    assert gate["connected"] is False
    assert gate["source"] == "none"
