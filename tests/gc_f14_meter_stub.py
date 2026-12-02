"""gc_f14 甲路：表计遥测空桩断流，禁以昨日遥测顶成今日正式考核。

正确性口径择一钉死：路径甲（整笔拒写）。接通校验与正式考核行同事务：
断流或跨日顶替 -> 事务失败、考核表不增；仅当同交易日实测遥测在册，
接通态与考核行才一并落笔。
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


def test_stub_names_meter_telemetry_and_pull_stays_dry():
    c = TestClient(app)
    h = G.auth(c)
    info = c.get("/api/stubs/scada_meter_bridge/").json()
    assert info["status"] == "not_implemented"
    assert info["meter_telemetry_table"] == "meter_telemetry"
    # 点名「表计遥测空桩」
    assert "表计遥测" in info["hint"]
    assert "meter_telemetry" in c.get("/api/health").json()["meta"]["tables"]

    r = c.post(
        "/api/stubs/scada_meter_bridge/pull",
        headers=h,
        json={"meter_ids": ["M-001"]},
    )
    assert r.status_code == 501
    assert "表计遥测" in r.json()["detail"]


def test_stub_dry_yesterday_topup_cannot_write_formal_assessment():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)
    yesterday = G.ensure_period(G.YESTERDAY)
    G.lock_congestion(c, h, today)
    # 夹具：昨日实测遥测在册，今日表计遥测空桩断流。
    G.seed_telemetry(yesterday, G.YESTERDAY, energy_mwh=88.0, source="actual")
    assert G.telemetry_rows(today) == []

    before = G.formal_count(today)
    r = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={
            "period_id": today,
            "assessed_mwh": 88.0,
            "penalty_yuan": 9600,
            "telemetry_period_id": yesterday,
            "meter_id": "M-001",
        },
    )
    # 甲路：整笔拒写，不得用昨日遥测顶成今日考核。
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    for token in ("表计遥测", "断流", "顶替"):
        assert token in detail, detail
    assert G.formal_count(today) == before  # 考核表不增
    assert G.formal_rows(today) == []  # 无新行

    reject_logs = c.get(
        "/api/audit/logs", headers=h, params={"action": "遥测顶替拒绝"}
    ).json()["items"]
    assert reject_logs, "顶替失败须留痕"
    assert reject_logs[0]["target"] == f"period:{today}"
    import json as _json

    detail = _json.loads(reject_logs[0]["detail_json"])
    assert detail["source_period"] == yesterday
    assert detail["reason"] == "cross_period_topup"
    # 失败事务不留互斥残锁
    assert G.lock_rows("race_gc_f14_meter_imb") == []


def test_cached_only_telemetry_cannot_back_formal_assessment():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)
    G.lock_congestion(c, h, today)
    # 夹具：今日只有缓存遥测，非实测。
    G.seed_telemetry(today, G.TODAY, energy_mwh=51.0, source="cache")

    before = G.formal_count(today)
    r = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={
            "period_id": today,
            "assessed_mwh": 51.0,
            "penalty_yuan": 1200,
            "telemetry_period_id": today,
        },
    )
    assert r.status_code == 409, r.text
    assert "断流" in r.json()["detail"]
    assert "表计遥测" in r.json()["detail"]
    assert G.formal_count(today) == before


def test_fully_dry_period_cannot_write_formal_even_without_telemetry_params():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)
    G.lock_congestion(c, h, today)
    assert G.telemetry_rows(today) == []

    before = G.formal_count(today)
    r = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={"period_id": today, "assessed_mwh": 33.3, "penalty_yuan": 2000},
    )
    assert r.status_code == 409, r.text
    assert "断流" in r.json()["detail"]
    assert G.formal_count(today) == before
    assert G.formal_rows(today) == []


def test_same_day_actual_telemetry_couples_gate_and_formal_row():
    c = TestClient(app)
    h = G.auth(c)
    today = G.period_id(c, h, G.TODAY)

    gate0 = c.get(
        "/api/imbalance/meter_gate", headers=h, params={"period_id": today}
    )
    assert gate0.status_code == 200
    assert gate0.json()["connected"] is False
    assert gate0.json()["source"] == "none"

    ingest = c.post(
        "/api/stubs/scada_meter_bridge/ingest",
        headers=h,
        json={
            "period_id": today,
            "unit_code": "U-TH-01",
            "meter_id": "M-001",
            "energy_mwh": 120.0,
        },
    )
    assert ingest.status_code == 200, ingest.text
    body = ingest.json()
    assert body["source"] == "actual"
    assert body["trade_date"] == G.TODAY
    assert body["meter_gate"]["connected"] is True

    gate1 = c.get(
        "/api/imbalance/meter_gate", headers=h, params={"period_id": today}
    ).json()
    assert gate1["connected"] is True
    assert gate1["source"] == "actual"

    G.lock_congestion(c, h, today)
    before = G.formal_count(today)
    ok = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={
            "period_id": today,
            "assessed_mwh": 120.0,
            "penalty_yuan": 6000,
            "telemetry_period_id": today,
            "meter_id": "M-001",
        },
    )
    assert ok.status_code == 200, ok.text
    payload = ok.json()
    # 接通态与考核行联改：实测同源同日落笔。
    assert payload["telemetry_source"] == "actual"
    assert payload["telemetry_date"] == G.TODAY
    assert "race_gc_f14_meter_imb" in payload["lock_key"]
    assert G.formal_count(today) == before + 1
    row = G.formal_rows(today)[-1]
    assert row["telemetry_source"] == "actual"
    assert row["telemetry_date"] == G.TODAY
    assert row["telemetry_period_id"] == today

    listing = c.get(
        "/api/imbalance/list", headers=h, params={"period_id": today}
    ).json()
    assert listing["meter_gate"]["connected"] is True
    formal = [x for x in listing["items"] if x["assessment_kind"] == "formal"]
    assert formal and formal[0]["telemetry_source"] == "actual"

    dash = c.get(f"/api/market/dashboard/{today}", headers=h).json()
    assert dash["meter_gate"]["connected"] is True
    assert dash["meter_gate"]["source"] == "actual"

    actions = {
        x["action"]
        for x in c.get("/api/audit/logs", headers=h, params={"limit": 50}).json()[
            "items"
        ]
    }
    assert "表计遥测接入" in actions
    assert "正式偏差考核" in actions
