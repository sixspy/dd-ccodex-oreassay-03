"""发运丙槽·并发争用红测：双路抢「发运证线互斥」须无锁双成者零。

占位键：发运证线互斥:lot:<lot_id>。
争用落败方零正式改（放行册零增、证书零增、批态不翻绿），只挂争用键。
"""
from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

import db as dbmod

LOT_CERTIFIED = 3   # LOT-FE-2403：正式证 2 + 交割 1，尚未放行；双路抢首放
LOT_UNCERT = 7      # LOT-TC-02 无证；two callers race a would-be bypass

RACE_WINNER = "race_ship_grade_release"


@pytest.fixture(scope="module")
def client():
    with TestClient(__import__("app").app) as c:
        yield c


def _auth(client, user="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _ledger():
    with dbmod.connect() as conn:
        return {
            "ship": [dict(r) for r in conn.execute("SELECT * FROM ship_releases ORDER BY id")],
            "official": conn.execute(
                "SELECT COUNT(*) c FROM grade_certs WHERE cert_kind='official' AND status='active'"
            ).fetchone()["c"],
            "lock": [dict(r) for r in conn.execute(
                "SELECT * FROM lock_events WHERE resource_key LIKE '发运证线互斥%' ORDER BY id"
            )],
        }


def race_ship_grade_release(client, lot_id, settle_id, code_prefix, headers_a, headers_b):
    """双会话压测入口：两路同批并发抢发运证线互斥。"""
    results: dict[str, object] = {}

    def worker(name, h, code):
        results[name] = client.post(
            "/api/ship/release",
            headers=h,
            json={"code": code, "lot_id": lot_id, "settle_id": settle_id, "berth": "丙槽"},
        )

    ta = threading.Thread(target=worker, args=("a", headers_a, f"{code_prefix}-A"), daemon=True)
    tb = threading.Thread(target=worker, args=("b", headers_b, f"{code_prefix}-B"), daemon=True)
    ta.start()
    time.sleep(0.02)
    tb.start()
    ta.join(20)
    tb.join(20)
    return results


def test_red_c_concurrent_ship_never_double_release(client):
    """红测丙：并发双路抢「发运证线互斥」，不得无锁双成。"""
    ha = _auth(client, "assayer", "assay123")
    hb = _auth(client, "admin", "admin123")
    key = f"发运证线互斥:lot:{LOT_CERTIFIED}"
    with dbmod.connect() as conn:
        conn.execute("DELETE FROM lock_events WHERE resource_key=?", (key,))
        conn.commit()

    res = race_ship_grade_release(client, LOT_CERTIFIED, 1, "SH-RACE-C", ha, hb)
    assert set(res) == {"a", "b"}, "双会话压测入口须两路都返回"
    codes = [r.status_code for r in res.values()]
    successes = codes.count(200)
    assert successes <= 1, f"无锁双成：{codes}"

    with dbmod.connect() as conn:
        mine = conn.execute(
            "SELECT COUNT(*) c FROM ship_releases WHERE code IN ('SH-RACE-C-A','SH-RACE-C-B') "
            "AND lot_id=?",
            (LOT_CERTIFIED,),
        ).fetchone()["c"]
        locks = conn.execute(
            "SELECT * FROM lock_events WHERE resource_key=?", (key,)
        ).fetchall()
    assert mine <= 1, "同批并发至多一单落放行册"
    assert len(locks) >= 1, "争用须落占位键"

    winner_code, loser_code = (
        ("SH-RACE-C-A", "SH-RACE-C-B") if res["a"].status_code == 200 else ("SH-RACE-C-B", "SH-RACE-C-A")
    )
    with dbmod.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM ship_releases WHERE code=?", (loser_code,)
        ).fetchone()["c"] == 0, "争用落败方零正式改"
        assert conn.execute(
            "SELECT COUNT(*) c FROM ship_releases WHERE code=? AND status='released'",
            (winner_code,),
        ).fetchone()["c"] == 1, "胜方一单落放行册"
        if res["a"].status_code == 200 and res["b"].status_code == 200:
            raise AssertionError("无锁双成")


def test_red_c_uncertified_race_zero_official(client):
    """红测丙延伸：无证批双路并发，两路均不得落放行册；只挂争用键。"""
    ha = _auth(client, "assayer", "assay123")
    hb = _auth(client, "admin", "admin123")
    before = _ledger()
    res = race_ship_grade_release(client, LOT_UNCERT, 3, "SH-RACE-C2", ha, hb)
    assert len(res) == 2
    after = _ledger()
    assert after["ship"] == before["ship"], "无证批并发零正式改"
    assert after["official"] == before["official"], "正式证零增"
    for r in res.values():
        assert r.status_code in (409, 423), f"无证并发须拒写: {r.status_code} {r.text}"
    assert any(e["resource_key"] == f"发运证线互斥:lot:{LOT_UNCERT}" for e in after["lock"]), "争用须挂键"
