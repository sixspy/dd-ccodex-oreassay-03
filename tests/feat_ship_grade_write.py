"""发运丙槽·甲路径红测：无正式品位证整笔拒写发运放行。

复现夹具：矿批 LOT-TC-02（lot 7）无自有正式品位证；交割单 ST-TC-7003 借库证
GC-CU-9001（属 LOT-CU-2401）。港务台当前仍把该批推到发运绿灯。

甲路径口径：无证发运触发整笔拒写并回滚，放行册正式位禁止落笔。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

import db as dbmod

LOT_TC02 = 7
SETTLE_TC02 = 3
BORROWED_CERT = "GC-CU-9001"


@pytest.fixture(scope="module")
def client():
    with TestClient(__import__("app").app) as c:
        yield c


def _auth(client, user="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _snapshot_ship():
    with dbmod.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM ship_releases ORDER BY id")]


def _official_cert_for_lot(lot_id: int) -> dict | None:
    with dbmod.connect() as conn:
        row = conn.execute(
            "SELECT gc.* FROM grade_certs gc JOIN sample_seals ss ON ss.id=gc.sample_id "
            "WHERE ss.lot_id=? AND gc.cert_kind='official' AND gc.status='active' "
            "ORDER BY gc.id DESC LIMIT 1",
            (lot_id,),
        ).fetchone()
        return dict(row) if row else None


def _count_official() -> int:
    with dbmod.connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM grade_certs WHERE cert_kind='official' AND status='active'"
        ).fetchone()["c"]


def test_red_a_lot_tc02_blocks_release(client):
    """红测甲：LOT-TC-02 无正式证，发运放行须整笔拒写且放行册零增。"""
    h = _auth(client)
    assert _official_cert_for_lot(LOT_TC02) is None, "夹具前提：本批无自有正式品位证"

    before = _snapshot_ship()
    official_before = _count_official()
    r = client.post(
        "/api/ship/release",
        headers=h,
        json={
            "code": "SH-TC-RED-A",
            "lot_id": LOT_TC02,
            "settle_id": SETTLE_TC02,
            "berth": "丙槽3号",
        },
    )
    assert r.status_code == 409, f"无正式证仍放行：{r.status_code} {r.text}"
    detail = r.json()["detail"]
    assert "正式品位证" in detail
    assert BORROWED_CERT in detail or "缺口" in detail, "拒放行须留证号缺口说明"

    after = _snapshot_ship()
    assert after == before, "放行册正式位禁止落笔（整笔回滚零增）"
    assert _count_official() == official_before, "正式证计数不得变化"
    with dbmod.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM ship_releases WHERE code='SH-TC-RED-A'"
        ).fetchone()["c"] == 0


def test_red_a_refusal_leaves_gap_note_and_audit(client):
    """红测甲附：拒放行须在原处留证号缺口说明并落审计，不写放行册。"""
    h = _auth(client)
    before = _snapshot_ship()
    r = client.post(
        "/api/ship/release",
        headers=h,
        json={"code": "SH-TC-RED-A2", "lot_id": LOT_TC02, "settle_id": SETTLE_TC02},
    )
    assert r.status_code == 409, r.text
    assert _snapshot_ship() == before
    with dbmod.connect() as conn:
        lot = conn.execute("SELECT note FROM ore_lots WHERE id=?", (LOT_TC02,)).fetchone()
        audits = conn.execute(
            "SELECT detail FROM audit_logs WHERE action='ship.refuse' AND target LIKE '%LOT-TC-02%' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert "证号缺口" in (lot["note"] or ""), "拒放行须在矿批备注留证号缺口说明"
    assert audits is not None, "拒放行须落审计动作 ship.refuse"
    assert "缺口" in audits["detail"]


def test_red_a_borrowed_cert_is_not_own_cert(client):
    """红测甲延伸：借库证不算本批正式证；同批同证号对齐才可放行。"""
    h = _auth(client)
    with dbmod.connect() as conn:
        settle = conn.execute(
            "SELECT * FROM settle_tonnes WHERE id=?", (SETTLE_TC02,)
        ).fetchone()
        cert = conn.execute(
            "SELECT * FROM grade_certs WHERE code=?", (BORROWED_CERT,)
        ).fetchone()
    assert settle["lot_id"] == LOT_TC02 and cert is not None
    # 证确属 LOT-CU-2401：证-样-批链路与发运批不同批
    with dbmod.connect() as conn:
        own_lot = conn.execute(
            "SELECT ss.lot_id FROM grade_certs gc JOIN sample_seals ss ON ss.id=gc.sample_id WHERE gc.id=?",
            (cert["id"],),
        ).fetchone()["lot_id"]
    assert own_lot != LOT_TC02, "夹具前提：证属他批"
    r = client.post(
        "/api/ship/release",
        headers=h,
        json={"code": "SH-TC-RED-A3", "lot_id": LOT_TC02, "settle_id": SETTLE_TC02},
    )
    assert r.status_code == 409, "跨批借证不得充当本批发运正式证"
