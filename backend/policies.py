"""业务写路径策略 — 封样、品位证、扣湿、交割、发运。"""
from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from db import audit
from locks import try_acquire


def require_lot_open(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
    if not row:
        raise HTTPException(404, "矿批不存在")
    if row["status"] not in ("open", "assaying", "settling"):
        raise HTTPException(409, f"矿批状态为 {row['status']}，不可继续取样封样")
    return row


def require_sample_sealed(conn: sqlite3.Connection, sample_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sample_id,)).fetchone()
    if not row:
        raise HTTPException(404, "矿样不存在")
    if row["status"] != "sealed":
        raise HTTPException(409, "须先封样冻结方可出具正式品位证")
    return row


def count_official_certs(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) c FROM grade_certs WHERE cert_kind='official' AND status='active'"
    ).fetchone()["c"]


def require_moisture_locked(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM moisture_cuts WHERE lot_id=? AND status='locked' ORDER BY id DESC LIMIT 1",
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须先锁定扣湿系数方可回写交割吨位")
    return row


def require_official_grade(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT gc.* FROM grade_certs gc
        JOIN sample_seals ss ON ss.id = gc.sample_id
        WHERE ss.lot_id=? AND gc.cert_kind='official' AND gc.status='active'
        ORDER BY gc.id DESC LIMIT 1
        """,
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须有有效正式品位证方可交割")
    return row


def require_settle_posted(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM settle_tonnes WHERE lot_id=? AND status='posted' ORDER BY id DESC LIMIT 1",
        (lot_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须先回写交割吨位方可发运放行")
    return row


SHIP_GRADE_LOCK = "发运证线互斥"


def ship_grade_lock_key(lot_id: int) -> str:
    """发运证线占位键：一矿批一互斥，证线与发运队列同批对齐。"""
    return f"{SHIP_GRADE_LOCK}:lot:{lot_id}"


def official_grade_for_lot(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row | None:
    """账实同票：证-样-批链路须与本矿批同批，方算本批正式品位证。"""
    return conn.execute(
        """
        SELECT gc.*, ss.lot_id AS cert_lot_id
        FROM grade_certs gc
        JOIN sample_seals ss ON ss.id = gc.sample_id
        WHERE ss.lot_id=? AND gc.cert_kind='official' AND gc.status='active'
        ORDER BY gc.id DESC LIMIT 1
        """,
        (lot_id,),
    ).fetchone()


def cert_gap_note(conn: sqlite3.Connection, lot_id: int, settle_id: int | None) -> str:
    """拒放行证号缺口说明：本批缺正式证，交割单借证属他批。"""
    lot = conn.execute("SELECT code FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
    lot_code = lot["code"] if lot else f"lot:{lot_id}"
    borrowed = None
    if settle_id is not None:
        st = conn.execute(
            "SELECT grade_cert_id FROM settle_tonnes WHERE id=?", (settle_id,)
        ).fetchone()
        if st and st["grade_cert_id"]:
            gc = conn.execute(
                "SELECT gc.code, ss.lot_id FROM grade_certs gc "
                "JOIN sample_seals ss ON ss.id=gc.sample_id WHERE gc.id=?",
                (st["grade_cert_id"],),
            ).fetchone()
            if gc and gc["lot_id"] != lot_id:
                borrowed = gc
    head = f"{lot_code} 证号缺口：本批无正式品位证"
    if borrowed:
        head += f"；交割借证 {borrowed['code']} 属他批（lot:{borrowed['lot_id']}）"
    return head


def refuse_ship_release(
    conn: sqlite3.Connection,
    actor: str,
    lot_id: int,
    settle_id: int | None,
    code: str,
) -> str:
    """拒放行留痕：矿批备注留证号缺口说明 + 审计。不写放行册。"""
    detail = cert_gap_note(conn, lot_id, settle_id)
    lot = conn.execute("SELECT code, note FROM ore_lots WHERE id=?", (lot_id,)).fetchone()
    lot_code = lot["code"] if lot else f"lot:{lot_id}"
    if lot is not None:
        prev = lot["note"] or ""
        merged = detail if detail in prev else ("；".join(p for p in (prev, detail) if p))
        conn.execute("UPDATE ore_lots SET note=? WHERE id=?", (merged, lot_id))
    audit(conn, actor, "ship.refuse", f"{lot_code}@{code}", detail)
    return detail


def guard_write_path(
    conn: sqlite3.Connection,
    resource_key: str,
    holder: str,
    *,
    mandatory: bool = True,
) -> None:
    """争用关键写路径时尝试持有化验台锁。"""
    if not try_acquire(conn, resource_key, holder, "写路径守卫"):
        if mandatory:
            raise HTTPException(409, f"写路径资源被占用：{resource_key}")