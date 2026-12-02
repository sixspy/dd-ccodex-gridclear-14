"""SCADA 表计桥接空桩（501）：点名「表计遥测空桩」，接入与断流均不伪造实测。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import meter_gate as mg
from auth import AuthHeader, require_dispatcher
from db import connect, now_iso, write_audit

router = APIRouter(prefix="/api/stubs/scada_meter_bridge", tags=["stubs"])


class MeterPullIn(BaseModel):
    meter_ids: list[str]
    period_id: int | None = None


class MeterIngestIn(BaseModel):
    period_id: int
    unit_code: str
    meter_id: str
    energy_mwh: float


@router.get("/")
def stub_info():
    return {
        "module": "scada_meter_bridge",
        "status": "not_implemented",
        "meter_telemetry_table": "meter_telemetry",
        "hint": "表计遥测空桩：现场表计采集尚未接入出清台，断流时不得以缓存或历史遥测顶替考核",
    }


@router.post("/pull")
def pull_meters(body: MeterPullIn, authorization: AuthHeader):
    require_dispatcher(authorization)
    raise HTTPException(501, "表计遥测空桩：SCADA 桥接未实现，无法拉取实时电量")


@router.post("/ingest")
def ingest_meter(body: MeterIngestIn, authorization: AuthHeader):
    """现场表计实测接入槽（入库即实测，接通态随之转真）。"""
    user = require_dispatcher(authorization)
    with connect() as conn:
        mg.require_period(conn, body.period_id)
        date = mg.trade_date_for_period(conn, body.period_id)
        conn.execute(
            """INSERT INTO meter_telemetry(period_id,trade_date,unit_code,meter_id,
               energy_mwh,source,captured_at,note)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                body.period_id,
                date,
                body.unit_code,
                body.meter_id,
                float(body.energy_mwh),
                "actual",
                now_iso(),
                "现场表计接入",
            ),
        )
        write_audit(
            conn,
            user,
            "表计遥测接入",
            f"period:{body.period_id}",
            {"meter_id": body.meter_id, "energy_mwh": body.energy_mwh},
        )
        gate = mg.meter_gate(conn, body.period_id)
        conn.commit()
    return {
        "period_id": body.period_id,
        "trade_date": date,
        "source": "actual",
        "meter_gate": gate,
    }


@router.get("/meters")
def list_meters(authorization: AuthHeader):
    require_dispatcher(authorization)
    raise HTTPException(501, "表计遥测空桩：SCADA 表计目录未接入")
