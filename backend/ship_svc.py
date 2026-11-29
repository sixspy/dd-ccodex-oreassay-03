"""发运放行（证线发运闸 · 甲路径）。

口径：无正式品位证禁止发运放行。
- 甲路径（本趟落地）：无证发运触发整笔拒写并回滚，放行册正式位禁止落笔；
  拒放行在原处留证号缺口说明，不进入影子草案（乙路径不混用）。
- 占位键「发运证线互斥:lot:<id>」：证线与发运队列同批对齐；争用落败方零正式改，
  只在 lock_events 挂争用键，放行册/证书/批态一律不动。
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from locks import claim_slot, free_slot, slot_holder, try_acquire
from policies import (
    official_grade_for_lot,
    refuse_ship_release,
    require_settle_posted,
    ship_grade_lock_key,
)

router = APIRouter(prefix="/api/ship", tags=["ship"])


class ShipBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    lot_id: int
    settle_id: int
    berth: str = ""
    note: str = ""


@router.get("")
def list_ship(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT sr.*, l.code lot_code FROM ship_releases sr "
                "JOIN ore_lots l ON l.id=sr.lot_id ORDER BY sr.id DESC"
            ).fetchall()
        )


def _contend(conn, lot_id: int, holder: str, reason: str) -> bool:
    """原子抢「发运证线互斥」占位；返回是否持有。"""
    key = ship_grade_lock_key(lot_id)
    if not claim_slot(conn, key, holder):
        return False
    # 占位成功后再落 lock_events 审计痕迹（争用键）。
    try_acquire(conn, key, holder, reason)
    conn.commit()
    return True


def _lost_contention(conn, lot_id: int, holder: str, code: str) -> HTTPException:
    """争用落败：零正式改，只挂争用键。"""
    key = ship_grade_lock_key(lot_id)
    other = slot_holder(conn, key)
    audit(conn, holder, "ship.contention", f"{code}@LOT:{lot_id}", f"证线互斥占用中：{other or '未知'}")
    conn.commit()
    return HTTPException(409, f"发运证线互斥占用中：{other or '未知'}；落败方零正式改")


@router.post("/release")
def release_ship(body: ShipBody, user=Depends(require_roles("assayer", "admin"))):
    """须有 posted 交割吨 + 本批自有正式品位证，二者同批矿号对齐才放行。"""
    with connect() as conn:
        try:
            held = _contend(conn, body.lot_id, user["username"], "发运放行")
            if not held:
                raise _lost_contention(conn, body.lot_id, user["username"], body.code)

            settle = conn.execute(
                "SELECT * FROM settle_tonnes WHERE id=? AND lot_id=?",
                (body.settle_id, body.lot_id),
            ).fetchone()
            if not settle or settle["status"] != "posted":
                require_settle_posted(conn, body.lot_id)

            # 证线与发运队列同批对齐：本批须有自有正式证（借库他不算）。
            cert = official_grade_for_lot(conn, body.lot_id)
            if cert is None:
                # 甲路径：整笔拒写并回滚，放行册零增；原处留证号缺口说明。
                conn.rollback()
                with connect() as gap_conn:
                    detail = refuse_ship_release(
                        gap_conn, user["username"], body.lot_id, body.settle_id, body.code
                    )
                    gap_conn.commit()
                raise HTTPException(409, f"无正式品位证禁止发运放行；{detail}")

            if conn.execute("SELECT id FROM ship_releases WHERE code=?", (body.code,)).fetchone():
                raise HTTPException(409, "放行单号重复")

            # 一矿批一放行：即便争用未撞上，同批不得再落第二张放行条。
            dup = conn.execute(
                "SELECT code FROM ship_releases WHERE lot_id=? AND status='released' LIMIT 1",
                (body.lot_id,),
            ).fetchone()
            if dup:
                raise HTTPException(409, f"该矿批已有放行条 {dup['code']}，同批不得二次放行")

            cur = conn.execute(
                "INSERT INTO ship_releases(code,lot_id,settle_id,status,released_at,released_by,berth,note) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    body.code,
                    body.lot_id,
                    body.settle_id,
                    "released",
                    time.time(),
                    user["username"],
                    body.berth,
                    body.note,
                ),
            )
            rid = cur.lastrowid
            conn.execute("UPDATE ore_lots SET status='released' WHERE id=?", (body.lot_id,))
            record_change(conn, "ship_releases", rid, "status", "", "released", user["username"])
            audit(
                conn,
                user["username"],
                "ship.release",
                body.code,
                f"{body.berth or '泊位待填'} · 证 {cert['code']} 同批对齐",
            )
            conn.commit()
            return row_to_dict(conn.execute("SELECT * FROM ship_releases WHERE id=?", (rid,)).fetchone())
        finally:
            if held:
                free_slot(conn, ship_grade_lock_key(body.lot_id), user["username"])
                conn.commit()
