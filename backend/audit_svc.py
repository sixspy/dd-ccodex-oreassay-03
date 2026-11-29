"""审计日志只读。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(
    user=Depends(current_user),
    action: str | None = Query(None),
    limit: int = Query(200, le=500),
):
    with connect() as conn:
        q = "SELECT * FROM audit_logs WHERE 1=1"
        args: list = []
        if action:
            q += " AND action LIKE ?"
            args.append(f"%{action}%")
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/ship-gate")
def ship_gate_summary(user=Depends(current_user), limit: int = Query(100, le=500)):
    """只核发运队列与品位证勾对的拒放行/争用留痕（不借链上话术）。"""
    with connect() as conn:
        refusals = rows_to_list(
            conn.execute(
                "SELECT * FROM audit_logs WHERE action IN ('ship.refuse','ship.contention') "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        )
        released = conn.execute(
            "SELECT COUNT(*) c FROM ship_releases WHERE status='released'"
        ).fetchone()
        return {
            "refusals": refusals,
            "released_count": released["c"],
            "note": "拒放行须留证号缺口说明；争用落败方零正式改",
        }
