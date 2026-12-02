"""偏差考核：正式入账须先有阻塞锁，且表计遥测须同交易日实测接通（gc_f14 甲路）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import meter_gate as mg
from auth import AuthHeader, require_dispatcher
from db import congestion_is_locked, connect, now_iso, write_audit

router = APIRouter(tags=["imbalance"])


class AssessFormalIn(BaseModel):
    period_id: int
    assessed_mwh: float
    penalty_yuan: float
    telemetry_period_id: int | None = None
    meter_id: str | None = None


class AssessDraftIn(BaseModel):
    period_id: int
    assessed_mwh: float
    penalty_yuan: float


def _items(conn, period_id: int | None) -> list[dict]:
    sql = """SELECT ia.*, dp.period_code, md.trade_date
             FROM imbalance_assessments ia
             JOIN delivery_periods dp ON dp.id=ia.period_id
             JOIN market_days md ON md.id=dp.market_day_id"""
    params: tuple = ()
    if period_id is not None:
        sql += " WHERE ia.period_id=?"
        params = (period_id,)
    sql += " ORDER BY ia.id DESC"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _gate_period(conn, period_id: int | None) -> int | None:
    if period_id is not None:
        return period_id
    row = conn.execute("SELECT id FROM delivery_periods ORDER BY id LIMIT 1").fetchone()
    return int(row["id"]) if row else None


def _gate(conn, period_id: int | None) -> dict:
    if period_id is None:
        return {"period_id": None, "date": None, "connected": False, "source": "none",
                "fake_connected": False, "stale_telemetry": False, "stub_bridge": mg.STUB_BRIDGE}
    return mg.meter_gate(conn, period_id)


@router.get("/api/imbalance/list")
def list_assessments(authorization: AuthHeader, period_id: int | None = None):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        items = _items(conn, period_id)
        gate = _gate(conn, _gate_period(conn, period_id))
    return {"items": items, "meter_gate": gate}


@router.get("/api/imbalance/meter_gate")
def meter_gate_state(authorization: AuthHeader, period_id: int):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        mg.require_period(conn, period_id)
        gate = mg.meter_gate(conn, period_id)
    return gate


@router.post("/api/imbalance/draft")
def assess_draft(body: AssessDraftIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO imbalance_assessments(period_id,assessed_mwh,penalty_yuan,
               assessment_kind,created_at,created_by)
               VALUES (?,?,?,?,?,?)""",
            (
                body.period_id,
                body.assessed_mwh,
                body.penalty_yuan,
                "draft",
                now_iso(),
                user,
            ),
        )
        write_audit(conn, user, "考核草案", f"period:{body.period_id}", {})
        conn.commit()
    return {"id": cur.lastrowid, "assessment_kind": "draft"}


@router.post("/api/imbalance/assess_formal")
def assess_formal(body: AssessFormalIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        mg.require_period(conn, body.period_id)
        if not congestion_is_locked(conn, body.period_id):
            raise HTTPException(409, "阻塞段未锁定，禁止正式偏差考核入账")

        key = mg.race_lock_key(body.period_id)
        try:
            # 先夺写锁：接通校验与正式考核行共处同一写事务（甲路）。
            mg.acquire_race_lock(conn, user, key)
        except mg.MeterContention:
            mg.note_contention(conn, user, key)
            raise HTTPException(409, "遥测顶替互斥被占用，正式考核栏禁写")

        try:
            # 甲路：无同交易日实测 / 缓存 / 跨日顶替 -> 整笔回滚，考核表不增、不残锁。
            source = mg.resolve_formal_source(
                conn, body.period_id, body.telemetry_period_id, body.meter_id
            )
        except mg.TelemetryReject as rej:
            conn.rollback()
            mg.note_reject(conn, user, body.period_id, rej.payload)
            raise HTTPException(409, rej.message)

        try:
            cur = conn.execute(
                """INSERT INTO imbalance_assessments(period_id,assessed_mwh,penalty_yuan,
                   assessment_kind,created_at,created_by,
                   telemetry_period_id,telemetry_source,telemetry_date)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    body.period_id,
                    body.assessed_mwh,
                    body.penalty_yuan,
                    "formal",
                    now_iso(),
                    user,
                    source["period_id"],
                    source["source"],
                    source["date"],
                ),
            )
            write_audit(
                conn,
                user,
                "正式偏差考核",
                f"period:{body.period_id}",
                {"telemetry": source, "lock_key": key},
            )
            mg.release_race_lock(conn, key)
            conn.commit()
        except Exception as exc:
            conn.rollback()
            if mg.is_contention_error(exc):
                # 唯一索引 / 写锁超时兜底：并发双成被库层拦下，败方仍记痕、正式栏零写。
                mg.note_contention(conn, user, key)
                raise HTTPException(409, "遥测顶替互斥被占用，正式考核栏禁写")
            raise
    return {
        "id": cur.lastrowid,
        "assessment_kind": "formal",
        "telemetry_source": source["source"],
        "telemetry_date": source["date"],
        "lock_key": key,
    }
