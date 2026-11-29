"""发运丙槽·总览假绿红测：无证队列不得被总览当成可发运绿灯。

总览须跨表联查账实同票：矿批→样→正式证→交割→放行。
无正式证的矿批即使有 posted 交割，也只能落入「无证待证」桶，不得算作可发运。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import db as dbmod

LOT_TC02 = 7
LOT_CERTIFIED = 4  # LOT-AU-2404：正式证 3 + 交割 2 + 放行 1，账实同票


@pytest.fixture(scope="module")
def client():
    with TestClient(__import__("app").app) as c:
        yield c


def _auth(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _dispatch_view(client, h):
    return client.get("/api/dashboard", headers=h).json()


def test_red_b_uncertified_queued_lot_not_dispatchable(client):
    """红测乙：无正式证的 LOT-TC-02 虽已交割，仍不得计入可发运绿灯。"""
    h = _auth(client)
    d = _dispatch_view(client, h)
    assert "dispatch" in d, "总览须给出账实同票的发运闸视图"
    queue = d["dispatch"]["queue"]
    rows = {r["lot_code"]: r for r in queue}
    assert "LOT-TC-02" in rows, "无证队列应显式列出而不是消失在统计里"
    tc = rows["LOT-TC-02"]
    assert tc["cert_status"] == "missing", "无正式证须标 missing"
    assert tc["dispatchable"] is False, "无正式证的队列不得是假绿"
    assert d["dispatch"]["uncertified_queued"] >= 1, "无证待证桶须计数"
    assert tc["lot_code"] not in d["dispatch"]["green_lot_codes"], "绿名单禁含无证批"


def test_red_b_certified_lot_is_dispatchable(client):
    """红测乙对照：账实同票的批才可入绿名单。"""
    h = _auth(client)
    d = _dispatch_view(client, h)
    rows = {r["lot_code"]: r for r in d["dispatch"]["queue"]}
    assert rows["LOT-AU-2404"]["cert_status"] == "present"
    assert "LOT-AU-2404" in d["dispatch"]["green_lot_codes"]
    assert rows["LOT-AU-2404"]["dispatchable"] is True


def test_red_b_green_total_matches_ledger(client):
    """红测乙计数：已放行批须 ⊆ 绿灯名单；绿灯名单禁含无证批（账实同票）。"""
    h = _auth(client)
    d = _dispatch_view(client, h)
    with dbmod.connect() as conn:
        released_lots = {
            r["code"]
            for r in conn.execute(
                "SELECT l.code FROM ship_releases sr JOIN ore_lots l ON l.id=sr.lot_id "
                "WHERE sr.status='released'"
            ).fetchall()
        }
        uncert_lots = {
            r["lot_code"] for r in d["dispatch"]["queue"] if r["cert_status"] == "missing"
        }
    green = set(d["dispatch"]["green_lot_codes"])
    assert released_lots <= green, "已放行批必须都在绿灯名单（账实同票）"
    assert green.isdisjoint(uncert_lots), "绿灯名单禁含无证批（禁假绿）"
    assert d["ship_released"] >= len(released_lots)
    for row in d["dispatch"]["queue"]:
        if row["dispatchable"]:
            assert row["cert_status"] == "present" and row["settle_code"], "可发运须证+交割双到位"

