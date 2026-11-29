"""化验台总览（证线发运闸）。

总览只核发运队列与品位证勾对：矿批→样→正式证→交割→放行 跨表联查账实同票。
无正式证的队列即使有 posted 交割，也只落入「无证待证」桶，不得假绿。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from auth import current_user
from db import PRODUCT_META, connect
from models import H3_CANDIDATES, SKELETON

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

SHIP_GATE = "无正式品位证禁止发运放行"


def _dispatch_gate(conn) -> dict:
    """发运闸视图：逐批勾对正式证与放行条（标量子查询取各表最近一票）。"""
    lots = conn.execute("SELECT id, code, status FROM ore_lots ORDER BY id").fetchall()

    queue, green = [], []
    uncert_queued = 0
    for lot in lots:
        lot_id = lot["id"]
        cert = conn.execute(
            "SELECT gc.code, gc.id FROM grade_certs gc JOIN sample_seals ss ON ss.id=gc.sample_id "
            "WHERE ss.lot_id=? AND gc.cert_kind='official' AND gc.status='active' "
            "ORDER BY gc.id DESC LIMIT 1",
            (lot_id,),
        ).fetchone()
        settle = conn.execute(
            "SELECT code, status FROM settle_tonnes WHERE lot_id=? AND status='posted' "
            "ORDER BY id DESC LIMIT 1",
            (lot_id,),
        ).fetchone()
        released = conn.execute(
            "SELECT code FROM ship_releases WHERE lot_id=? AND status='released' "
            "ORDER BY id DESC LIMIT 1",
            (lot_id,),
        ).fetchone()

        cert_present = cert is not None
        dispatchable = cert_present and settle is not None
        if settle is not None and not cert_present:
            uncert_queued += 1
        queue.append(
            {
                "lot_id": lot_id,
                "lot_code": lot["code"],
                "lot_status": lot["status"],
                "cert_status": "present" if cert_present else "missing",
                "cert_code": cert["code"] if cert else None,
                "settle_code": settle["code"] if settle else None,
                "release_code": released["code"] if released else None,
                "dispatchable": bool(dispatchable),
            }
        )
        if dispatchable:
            green.append(lot["code"])
    return {
        "gate": SHIP_GATE,
        "queue": queue,
        "green_lot_codes": green,
        "green_total": len(green),
        "uncertified_queued": uncert_queued,
        "note": "账实同票：证册正式位与发运队列须同批矿号对齐",
    }


@router.get("")
def dashboard(user=Depends(current_user)):
    with connect() as conn:
        def c(sql: str, args=()) -> int:
            return conn.execute(sql, args).fetchone()[0]

        lots_by = {
            r["status"]: r["c"]
            for r in conn.execute("SELECT status, COUNT(*) c FROM ore_lots GROUP BY status").fetchall()
        }
        samples_sealed = c("SELECT COUNT(*) FROM sample_seals WHERE status='sealed'")
        samples_draft = c("SELECT COUNT(*) FROM sample_seals WHERE status='draft'")
        official_certs = c(
            "SELECT COUNT(*) FROM grade_certs WHERE cert_kind='official' AND status='active'"
        )
        moisture_locked = c("SELECT COUNT(*) FROM moisture_cuts WHERE status='locked'")
        settle_posted = c("SELECT COUNT(*) FROM settle_tonnes WHERE status='posted'")
        ship_released = c("SELECT COUNT(*) FROM ship_releases WHERE status='released'")
        pending_assay = c("SELECT COUNT(*) FROM assay_runs WHERE status='running'")
        dispatch = _dispatch_gate(conn)
        return {
            "product": PRODUCT_META["name"],
            "domain": PRODUCT_META["domain"],
            "sub": PRODUCT_META["sub"],
            "skeleton": SKELETON,
            "h3_candidates": list(H3_CANDIDATES),
            "mines": c("SELECT COUNT(*) FROM mines"),
            "ore_lots": c("SELECT COUNT(*) FROM ore_lots"),
            "lots_by_status": lots_by,
            "samples_sealed": samples_sealed,
            "samples_draft": samples_draft,
            "official_grade_certs": official_certs,
            "moisture_locked": moisture_locked,
            "settle_posted": settle_posted,
            "ship_released": ship_released,
            "assay_running": pending_assay,
            "open_rejects": c("SELECT COUNT(*) FROM reject_reasays WHERE status='open'"),
            "lab_benches": c("SELECT COUNT(*) FROM lab_benches"),
            "dispatch": dispatch,
            "ship_gate": {"rule": SHIP_GATE, "uncertified_queued": dispatch["uncertified_queued"]},
        }
