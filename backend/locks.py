"""化验台资源争用锁 — lock_events 表。"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list

router = APIRouter(prefix="/api/locks", tags=["locks"])


class LockBody(BaseModel):
    resource_key: str
    reason: str = ""


def _holder(conn, resource_key: str) -> str | None:
    row = conn.execute(
        """
        SELECT holder FROM lock_events
        WHERE resource_key=? AND action='acquire'
        AND id > COALESCE(
          (SELECT MAX(id) FROM lock_events WHERE resource_key=? AND action='release'), 0
        )
        ORDER BY id DESC LIMIT 1
        """,
        (resource_key, resource_key),
    ).fetchone()
    return row["holder"] if row else None


def try_acquire(conn, resource_key: str, holder: str, reason: str = "") -> bool:
    existing = _holder(conn, resource_key)
    if existing and existing != holder:
        return False
    if existing:
        return True
    code = f"LK-{int(time.time() * 1000) % 10_000_000:07d}-{os.urandom(2).hex()}"
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (code, resource_key, holder, "acquire", reason, time.time()),
    )
    return True


def claim_slot(conn, resource_key: str, holder: str) -> bool:
    """原子占位：唯一键插入成功即持有，失败即落败（无锁双成不可发生）。

    仅用于「发运证线互斥」等正式写闸；与 lock_events 审计流互补：
    write_slots 是硬互斥占位，lock_events 留争用痕迹。
    """
    if conn.execute("SELECT holder FROM write_slots WHERE resource_key=?", (resource_key,)).fetchone():
        return False
    try:
        conn.execute(
            "INSERT INTO write_slots(resource_key,holder,acquired_at) VALUES(?,?,?)",
            (resource_key, holder, time.time()),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        conn.rollback()
        return False


def free_slot(conn, resource_key: str, holder: str) -> None:
    row = conn.execute("SELECT holder FROM write_slots WHERE resource_key=?", (resource_key,)).fetchone()
    if not row:
        return
    if row["holder"] != holder:
        raise HTTPException(409, "仅占位持有者方可释放")
    conn.execute("DELETE FROM write_slots WHERE resource_key=?", (resource_key,))
    conn.commit()


def slot_holder(conn, resource_key: str) -> str | None:
    row = conn.execute("SELECT holder FROM write_slots WHERE resource_key=?", (resource_key,)).fetchone()
    return row["holder"] if row else None


def release(conn, resource_key: str, holder: str | None = None) -> None:
    cur = _holder(conn, resource_key)
    if not cur:
        return
    if holder and cur != holder:
        raise HTTPException(409, "仅持有者方可释放")
    code = f"LKR-{int(time.time() * 1000) % 10_000_000:07d}-{os.urandom(2).hex()}"
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (code, resource_key, holder or cur, "release", "", time.time()),
    )


@router.get("")
def list_lock_events(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute("SELECT * FROM lock_events ORDER BY id DESC LIMIT 200").fetchall()
        )


@router.get("/active")
def list_active(user=Depends(current_user)):
    with connect() as conn:
        keys = conn.execute(
            "SELECT DISTINCT resource_key FROM lock_events"
        ).fetchall()
        out = []
        for k in keys:
            h = _holder(conn, k["resource_key"])
            if h:
                out.append({"resource_key": k["resource_key"], "holder": h})
        return out


@router.post("/acquire")
def acquire_lock(body: LockBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        ok = try_acquire(conn, body.resource_key, user["username"], body.reason)
        if not ok:
            row = conn.execute(
                """
                SELECT holder FROM lock_events
                WHERE resource_key=? AND action='acquire'
                ORDER BY id DESC LIMIT 1
                """,
                (body.resource_key,),
            ).fetchone()
            raise HTTPException(409, f"化验台占用中：{row['holder'] if row else '未知'}")
        audit(conn, user["username"], "lock.acquire", body.resource_key, body.reason)
        conn.commit()
        return {"ok": True, "resource_key": body.resource_key}


@router.post("/release")
def release_lock(body: LockBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        release(conn, body.resource_key, user["username"])
        audit(conn, user["username"], "lock.release", body.resource_key, body.reason)
        conn.commit()
        return {"ok": True}