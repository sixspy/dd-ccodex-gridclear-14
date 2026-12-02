"""表计遥测接通态与「遥测顶替互斥」争用段（gc_f14）。

甲路口径唯一：表计遥测断流或跨日顶替时，正式考核整笔拒写；
接通校验、互斥占位与正式考核行落在同一事务内，失败即回滚不留行、不残锁。
"""
from __future__ import annotations

from fastapi import HTTPException

from db import write_audit, now_iso

RACE_KEY_PREFIX = "race_gc_f14_meter_imb"
LOCK_TTL_SECONDS = 300
STUB_BRIDGE = "表计遥测空桩"


class TelemetryReject(Exception):
    """表计遥测断流 / 顶替：须整笔拒写并留痕。"""

    def __init__(self, message: str, payload: dict):
        super().__init__(message)
        self.message = message
        self.payload = payload


class MeterContention(Exception):
    """遥测顶替互斥被他人占用：败方记痕，正式考核栏禁写。"""

    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def race_lock_key(period_id: int) -> str:
    return f"{RACE_KEY_PREFIX}:{period_id}"


def trade_date_for_period(conn, period_id: int) -> str | None:
    row = conn.execute(
        """SELECT md.trade_date FROM delivery_periods dp
           JOIN market_days md ON md.id=dp.market_day_id
           WHERE dp.id=?""",
        (period_id,),
    ).fetchone()
    return row["trade_date"] if row else None


def meter_gate(conn, period_id: int) -> dict:
    """派生接通态：仅同交易日实测遥测才算接通；缓存不得映成实测假通。"""
    date = trade_date_for_period(conn, period_id)
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM meter_telemetry WHERE period_id=? ORDER BY id",
            (period_id,),
        ).fetchall()
    ]
    actual = [r for r in rows if r["source"] == "actual" and r["trade_date"] == date]
    cache = [r for r in rows if r["source"] == "cache"]
    if actual:
        source = "actual"
    elif cache:
        source = "cache"
    elif rows:
        # 跨日遗留的实测对本时段亦非实测，标注 stale，绝不标 actual。
        source = "stale"
    else:
        source = "none"
    return {
        "period_id": period_id,
        "date": date,
        "connected": bool(actual),
        "source": source,
        # 缓存遥测永不映射为实测：该标志恒为 False，供考核页断言假通未发生。
        "fake_connected": False,
        "stale_telemetry": bool(not actual and rows),
        "actual_rows": len(actual),
        "cache_rows": len(cache),
        "stub_bridge": STUB_BRIDGE,
    }


def _actual_rows(conn, period_id: int, date: str, meter_id: str | None):
    sql = (
        "SELECT * FROM meter_telemetry WHERE period_id=? AND source='actual' "
        "AND trade_date=?"
    )
    params: list = [period_id, date]
    if meter_id:
        sql += " AND meter_id=?"
        params.append(meter_id)
    return conn.execute(sql, params).fetchall()


def resolve_formal_source(
    conn,
    period_id: int,
    telemetry_period_id: int | None = None,
    meter_id: str | None = None,
) -> dict:
    """裁定正式考核的遥测来源；不达标即抛 TelemetryReject（甲路：整笔拒写）。

    严格口径：正式考核只接受同交易日实测遥测。无实测 / 仅缓存 / 跨日顶替
    一律拒写；不存在「不带遥测参数即可手工落正式行」的旁路。
    """
    src_period = telemetry_period_id if telemetry_period_id is not None else period_id
    if src_period != period_id:
        # 断流顶替：禁止把昨日/他日遥测顶成今日考核。
        raise TelemetryReject(
            f"表计遥测断流：禁止以历史遥测顶替今日正式考核（源时段 {src_period}）",
            {"source_period": src_period, "reason": "cross_period_topup"},
        )
    date = trade_date_for_period(conn, period_id)
    gate = meter_gate(conn, period_id)
    actual = _actual_rows(conn, period_id, date, meter_id)
    if actual:
        return {
            "source": "actual",
            "date": date,
            "period_id": period_id,
            "meter_ids": sorted({r["meter_id"] for r in actual}),
        }
    reason_map = {
        "cache": "cached_telemetry",
        "stale": "stale_telemetry",
        "none": "no_stream",
    }
    raise TelemetryReject(
        "表计遥测断流：本时段无同交易日实测数据，禁止写入正式考核（缓存遥测不可冒充实测）",
        {"source_period": period_id, "reason": reason_map.get(gate["source"], "no_stream")},
    )


def acquire_race_lock(conn, user: str, key: str) -> None:
    """立即串行化抢占互斥段 + 预检正式行。

    BEGIN IMMEDIATE 先夺写锁，使并发请求真正串行：胜者落笔并释放；
    后至者要么见到互斥仍占用，要么见到正式行已落，均整笔拒写。
    """
    conn.execute("BEGIN IMMEDIATE")
    cur = conn.execute(
        """INSERT OR IGNORE INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
           VALUES (?,?,?,?)""",
        (key, user, now_iso(), LOCK_TTL_SECONDS),
    )
    if cur.rowcount == 0:
        conn.rollback()
        raise MeterContention(key)
    period_id = int(key.rsplit(":", 1)[1])
    if conn.execute(
        """SELECT 1 FROM imbalance_assessments
           WHERE period_id=? AND assessment_kind='formal' LIMIT 1""",
        (period_id,),
    ).fetchone():
        conn.rollback()
        raise MeterContention(f"{key}:formal-exists")


def is_contention_error(exc: Exception) -> bool:
    """库层并发冲突均记为遥测顶替互斥争用：

    - IntegrityError：唯一索引兜底拦下的并发双成；
    - OperationalError("database is locked")：写锁等待超时的败方。
    """
    import sqlite3

    if isinstance(exc, sqlite3.IntegrityError):
        return True
    return (
        isinstance(exc, sqlite3.OperationalError)
        and "locked" in str(exc).lower()
    )


def release_race_lock(conn, key: str) -> None:
    conn.execute("DELETE FROM row_locks WHERE lock_key=?", (key,))


def note_contention(conn, user: str, key: str) -> None:
    write_audit(conn, user, "争用失败", key, {"segment": "遥测顶替互斥"})
    conn.commit()


def note_reject(conn, user: str, period_id: int, payload: dict) -> None:
    write_audit(conn, user, "遥测顶替拒绝", f"period:{period_id}", payload)
    conn.commit()


def require_period(conn, period_id: int) -> None:
    if not conn.execute(
        "SELECT id FROM delivery_periods WHERE id=?", (period_id,)
    ).fetchone():
        raise HTTPException(404, "交割时段不存在")
