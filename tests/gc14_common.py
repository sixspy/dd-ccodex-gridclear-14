"""gc_f14 夹具公用件：表计遥测空桩断流 与 偏差考核写口。

本模块只做三件事：
1. 复用线上登录（dispatcher/grid123）；
2. 造「遥测空桩断流却考核有值」的夹件（昨日实测顶今日考核、缓存遥测冒充实测）；
3. 直读库表断言 考核行 / 互斥锁 的落库结果。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi.testclient import TestClient

import db

TODAY = "2026-11-30"
YESTERDAY = "2026-11-28"

# 槽位与实现必须一致：测试先钉死表计遥测空桩的落库列。
METER_DDL = """
CREATE TABLE IF NOT EXISTS meter_telemetry(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  period_id INTEGER NOT NULL,
  trade_date TEXT NOT NULL,
  unit_code TEXT NOT NULL,
  meter_id TEXT NOT NULL,
  energy_mwh REAL NOT NULL,
  source TEXT NOT NULL,
  captured_at TEXT NOT NULL,
  note TEXT
)
"""

INSERT_METER = """
INSERT INTO meter_telemetry(period_id,trade_date,unit_code,meter_id,energy_mwh,
  source,captured_at,note)
VALUES (?,?,?,?,?,?,?,?)
"""


def auth(c: TestClient, user: str = "dispatcher", password: str = "grid123") -> dict:
    r = c.post("/api/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def period_id(c: TestClient, h: dict, trade_date: str, code: str | None = None) -> int:
    items = c.get("/api/market/periods", headers=h).json()["items"]
    cands = [
        p
        for p in items
        if p["trade_date"] == trade_date and (code is None or p["period_code"] == code)
    ]
    assert cands, f"交易日 {trade_date} 无交割时段"
    return int(cands[0]["id"])


def ensure_period(trade_date: str, code: str = "P-1700") -> int:
    """在既有交易日下补一个交割时段（仅供昨日遥测源使用），不改共享种子排序。"""
    raw = sqlite3.connect(str(db.DB_PATH), timeout=30)
    try:
        md = raw.execute(
            "SELECT id FROM market_days WHERE trade_date=?", (trade_date,)
        ).fetchone()
        assert md, f"交易日 {trade_date} 未在种子中"
        cur = raw.execute(
            """INSERT INTO delivery_periods(market_day_id,period_code,hour_start,hour_end,
               demand_mwh,gate_state) VALUES (?,?,?,?,?,?)""",
            (md[0], code, "17:00", "17:30", 402.0, "closed"),
        )
        raw.commit()
        return int(cur.lastrowid)
    finally:
        raw.close()


def lock_congestion(c: TestClient, h: dict, pid: int, remark: str = "断面越限") -> dict:
    r = c.post(f"/api/congestion/{pid}/lock", headers=h, json={"remark": remark})
    assert r.status_code == 200, r.text
    return r.json()


def seed_telemetry(
    period: int,
    trade_date: str,
    *,
    unit_code: str = "U-TH-01",
    meter_id: str = "M-001",
    energy_mwh: float = 100.0,
    source: str = "actual",
    captured_at: str | None = None,
    note: str = "",
) -> None:
    """直写表计遥测槽位：既造昨日实测，也造今日缓存。"""
    raw = sqlite3.connect(str(db.DB_PATH), timeout=30)
    try:
        raw.execute(METER_DDL)
        raw.execute(
            INSERT_METER,
            (
                period,
                trade_date,
                unit_code,
                meter_id,
                float(energy_mwh),
                source,
                captured_at or f"{trade_date}T08:15:00",
                note,
            ),
        )
        raw.commit()
    finally:
        raw.close()


def formal_count(period: int) -> int:
    with db.connect() as conn:
        row = conn.execute(
            """SELECT COUNT(*) c FROM imbalance_assessments
               WHERE period_id=? AND assessment_kind='formal'""",
            (period,),
        ).fetchone()
    return int(row["c"])


def formal_rows(period: int) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT * FROM imbalance_assessments
               WHERE period_id=? AND assessment_kind='formal'
               ORDER BY id""",
            (period,),
        ).fetchall()
    return [dict(r) for r in rows]


def telemetry_rows(period: int) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM meter_telemetry WHERE period_id=? ORDER BY id",
            (period,),
        ).fetchall()
    return [dict(r) for r in rows]


def lock_rows(key_prefix: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM row_locks WHERE lock_key LIKE ?", (key_prefix + "%",)
        ).fetchall()
    return [dict(r) for r in rows]
