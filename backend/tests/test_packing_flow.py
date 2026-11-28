"""打包交付站端到端：登记归属、草稿不占实物、原子争抢、漏扫、越界、封后旧稿、重复发运。"""
import uuid

from app.db import SessionLocal
from app.models import (
    AuctionItem,
    Bid,
    PackingBox,
    PackingItem,
    PackingPlacement,
    SettlementAttempt,
    Wallet,
)


def _idem(prefix="p"):
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


# ------------------------------------------------------------ 辅助：造一件已成交实物
def _settled_item(client, host_headers, *, title="打包测试物", price=20, wallet_name="甲的钱包"):
    """直接落一条已成交（SETTLED）交易，返回 auction_item_id 与 wallet_id。"""
    db = SessionLocal()
    wallet = db.query(Wallet).filter(Wallet.name == wallet_name).one()
    item = AuctionItem(title=title, description="", start_price=price, increment=1,
                       deadline=None, status="SETTLED", sale_price=price)
    # deadline 需要值：用当前时间
    from datetime import datetime, timezone
    item.deadline = datetime.now(timezone.utc)
    item.settled_at = datetime.now(timezone.utc)
    db.add(item)
    db.flush()
    from sqlalchemy import text

    seq = int(db.execute(text("SELECT nextval('accept_seq_seq')")).scalar_one())
    bid = Bid(item_id=item.id, wallet_id=wallet.id, max_price=price, accept_seq=seq,
              status="FILLED", frozen_amount=price, idem_key=f"t-{uuid.uuid4().hex[:12]}",
              filled_price=price, filled_at=datetime.now(timezone.utc))
    db.add(bid)
    db.flush()
    item.winner_bid_id = bid.id
    db.add(SettlementAttempt(item_id=item.id, phase="COMMITTED", winner_bid_id=bid.id,
                             sale_price=price, finished_at=datetime.now(timezone.utc),
                             note="test"))
    db.commit()
    out = {"auction_item_id": item.id, "wallet_id": wallet.id, "price": price}
    db.close()
    return out


def _register(client, headers, auction_item_id, item_no, w, h):
    return client.post("/api/packing/items", headers=headers, json={
        "auction_item_id": auction_item_id, "item_no": item_no,
        "width": w, "height": h, "idem_key": _idem(),
    })


def _plan(client, headers, wallet_id, strategy="auto"):
    return client.post("/api/packing/plans", headers=headers, json={
        "wallet_id": wallet_id, "strategy": strategy,
    })


def _apply(client, headers, plan_id):
    return client.post(f"/api/packing/plans/{plan_id}/apply", headers=headers,
                       json={"idem_key": _idem("ap")})


def _scan(client, headers, box_no, item_no, x=None, y=None):
    payload = {"box_no": box_no, "item_no": item_no, "idem_key": _idem("sc")}
    if x is not None:
        payload["x"] = x
    if y is not None:
        payload["y"] = y
    return client.post("/api/packing/scan", headers=headers, json=payload)


def _seal(client, headers, box_no):
    return client.post(f"/api/packing/boxes/{box_no}/seal", headers=headers,
                       json={"idem_key": _idem("se")})


def _ship(client, headers, box_no):
    return client.post(f"/api/packing/boxes/{box_no}/ship", headers=headers,
                       json={"idem_key": _idem("sh")})


# ------------------------------------------------------------ 登记
def test_register_requires_settled_trade(client, auth):
    # 未成交的拍品不能登记实物
    r = client.post("/api/packing/items", headers=auth.host, json={
        "auction_item_id": 1, "item_no": "X-1", "width": 10, "height": 10,
        "idem_key": _idem(),
    })
    assert r.status_code == 422


def test_register_unique_item_no_and_one_per_trade(client, auth):
    t = _settled_item(client, auth.host)
    assert _register(client, auth.host, t["auction_item_id"], "NO-1", 60, 60).status_code == 201
    # 同物品号重复
    t2 = _settled_item(client, auth.host, title="另一件")
    r = _register(client, auth.host, t2["auction_item_id"], "NO-1", 40, 40)
    assert r.status_code == 409
    # 同一成交单重复登记
    r = _register(client, auth.host, t["auction_item_id"], "NO-OTHER", 40, 40)
    assert r.status_code == 409


def test_registered_item_carries_settlement_attribution(client, auth):
    t = _settled_item(client, auth.host, wallet_name="乙的钱包")
    r = _register(client, auth.host, t["auction_item_id"], "NO-ATTR", 30, 30)
    assert r.status_code == 201
    body = r.json()
    assert body["wallet_id"] == t["wallet_id"]
    assert body["wallet_name"] == "乙的钱包"
    assert body["sale_price"] == t["price"]
    assert body["status"] == "REGISTERED"


# ------------------------------------------------------------ 题目示例 + 草稿不占实物
def test_textbook_two_boxes_and_draft_not_occupied(client, auth):
    """60×60、40×40、40×60 同一买方：货架 2 箱；应用后草稿不占实物，扫码才占用。"""
    t1 = _settled_item(client, auth.host, title="物60")
    t2 = _settled_item(client, auth.host, title="物40")
    t3 = _settled_item(client, auth.host, title="物40x60")
    wallet_id = t1["wallet_id"]
    _register(client, auth.host, t1["auction_item_id"], "T-60", 60, 60)
    _register(client, auth.host, t2["auction_item_id"], "T-40", 40, 40)
    _register(client, auth.host, t3["auction_item_id"], "T-4060", 40, 60)

    plan = _plan(client, auth.alice, wallet_id, strategy="shelf")
    assert plan.status_code == 201, plan.text
    pj = plan.json()
    assert pj["box_count"] == 2 and pj["feasible"] and pj["cost"] == 20
    # 实际坐标可见
    placed = {p["key"]: (p["x"], p["y"]) for box in pj["boxes"] for p in box["placements"]}
    assert placed["T-60"] == (0, 0) and placed["T-40"] == (60, 0)
    # 空区与候选量可见
    assert all("free" in box for box in pj["boxes"])
    assert pj["candidates"] >= 3

    applied = _apply(client, auth.alice, pj["id"])
    assert applied.status_code == 200, applied.text
    box_nos = [b["box_no"] for b in applied.json()["boxes"]]
    assert len(box_nos) == 2

    # 草稿不占实物：所有摆放 scanned=False，实物仍是 REGISTERED
    boxes = client.get("/api/packing/boxes", params={"wallet_id": wallet_id},
                       headers=auth.alice).json()
    assert all(not pl["scanned"] for b in boxes for pl in b["placements"])
    items = client.get("/api/packing/items", params={"wallet_id": wallet_id},
                       headers=auth.alice).json()
    assert {i["status"] for i in items} == {"REGISTERED"}

    # 实扫第一箱两件 -> 占用
    r1 = _scan(client, auth.alice, box_nos[0], "T-60")
    assert r1.status_code == 200, r1.text
    assert (r1.json()["x"], r1.json()["y"]) == (0, 0)
    r2 = _scan(client, auth.alice, box_nos[0], "T-40")
    assert r2.status_code == 200 and (r2.json()["x"], r2.json()["y"]) == (60, 0)

    items = client.get("/api/packing/items", params={"wallet_id": wallet_id},
                       headers=auth.alice).json()
    status = {i["item_no"]: i["status"] for i in items}
    assert status["T-60"] == "PACKED" and status["T-40"] == "PACKED"
    assert status["T-4060"] == "REGISTERED"  # 未扫仍不占用

    # 封第一箱（两件都已实扫）
    sealed = _seal(client, auth.alice, box_nos[0])
    assert sealed.status_code == 200, sealed.text
    assert sealed.json()["manifest_hash"]


def test_search_route_single_box(client, auth):
    t1 = _settled_item(client, auth.host)
    t2 = _settled_item(client, auth.host)
    t3 = _settled_item(client, auth.host)
    wid = t1["wallet_id"]
    _register(client, auth.host, t1["auction_item_id"], "S-60", 60, 60)
    _register(client, auth.host, t2["auction_item_id"], "S-40", 40, 40)
    _register(client, auth.host, t3["auction_item_id"], "S-4060", 40, 60)
    pj = _plan(client, auth.alice, wid, strategy="search").json()
    assert pj["box_count"] == 1 and pj["cost"] == 10 and pj["feasible"]


# ------------------------------------------------------------ 同买方 / 他箱争抢
def test_same_buyer_only(client, auth):
    t1 = _settled_item(client, auth.host, wallet_name="甲的钱包")
    t2 = _settled_item(client, auth.host, wallet_name="乙的钱包")
    _register(client, auth.host, t1["auction_item_id"], "OWN-A", 40, 40)
    _register(client, auth.host, t2["auction_item_id"], "OWN-B", 40, 40)
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    box_no = _apply(client, auth.alice, pj["id"]).json()["boxes"][0]["box_no"]
    # 乙的实物不能扫进甲箱
    r = _scan(client, auth.alice, box_no, "OWN-B")
    assert r.status_code == 409
    assert "同买方" in r.json()["detail"]


def test_competing_box_cannot_take_scanned_item(client, auth):
    """同一实物已被箱 A 实扫，不能再被箱 B 领取。"""
    t1 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "CLAIM-1", 40, 40)
    db = SessionLocal()
    w = db.get(Wallet, t1["wallet_id"])
    db.add_all([
        PackingBox(box_no="BOX-CLAIM-A", wallet_id=w.id, status="DRAFT", price=10),
        PackingBox(box_no="BOX-CLAIM-B", wallet_id=w.id, status="DRAFT", price=10),
    ])
    db.commit()
    db.close()
    assert _scan(client, auth.alice, "BOX-CLAIM-A", "CLAIM-1").status_code == 200
    r = _scan(client, auth.alice, "BOX-CLAIM-B", "CLAIM-1")
    assert r.status_code == 409
    assert "实扫领取" in r.json()["detail"]


def test_atomic_claim_concurrent_same_item(client, auth):
    """两个箱并发抢同一实物：恰好一个实扫成功。"""
    import threading

    t1 = _settled_item(client, auth.host)
    t2 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "ATOM-1", 40, 40)
    _register(client, auth.host, t2["auction_item_id"], "ATOM-2", 40, 40)
    # 两件分别布局到不同箱：用 search 也许并箱，这里直接手动建两箱
    db = SessionLocal()
    w = db.get(Wallet, t1["wallet_id"])
    b1 = PackingBox(box_no="BOX-A", wallet_id=w.id, status="DRAFT", price=10)
    b2 = PackingBox(box_no="BOX-B", wallet_id=w.id, status="DRAFT", price=10)
    db.add_all([b1, b2])
    db.commit()
    db.close()

    results = []
    lock = threading.Lock()

    def worker(box_no):
        r = _scan(client, auth.alice, box_no, "ATOM-1")
        with lock:
            results.append(r.status_code)

    t_a = threading.Thread(target=worker, args=("BOX-A",))
    t_b = threading.Thread(target=worker, args=("BOX-B",))
    t_a.start(); t_b.start(); t_a.join(); t_b.join()
    assert sorted(results) == [200, 409]

    db = SessionLocal()
    item = db.query(PackingItem).filter(PackingItem.item_no == "ATOM-1").one()
    scanned = db.query(PackingPlacement).filter(
        PackingPlacement.packing_item_id == item.id,
        PackingPlacement.scanned.is_(True)).all()
    assert len(scanned) == 1
    db.close()


# ------------------------------------------------------------ 漏扫 / 封箱
def test_seal_rejected_when_unscanned_draft(client, auth):
    t1 = _settled_item(client, auth.host)
    t2 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "MISS-1", 40, 40)
    _register(client, auth.host, t2["auction_item_id"], "MISS-2", 40, 40)
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    box_no = _apply(client, auth.alice, pj["id"]).json()["boxes"][0]["box_no"]
    _scan(client, auth.alice, box_no, "MISS-1")  # 只扫一件
    r = _seal(client, auth.alice, box_no)
    assert r.status_code == 409
    assert "漏扫" in r.json()["detail"] or "未实扫" in r.json()["detail"]


def test_seal_then_manifest_frozen_and_ship(client, auth):
    t1 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "SHIP-1", 50, 50)
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    box_no = _apply(client, auth.alice, pj["id"]).json()["boxes"][0]["box_no"]
    _scan(client, auth.alice, box_no, "SHIP-1")
    assert _seal(client, auth.alice, box_no).status_code == 200

    # 封后清单不可改：不能扫码、不能移除
    assert _scan(client, auth.alice, box_no, "SHIP-1").status_code == 409
    r = client.post("/api/packing/remove", headers=auth.alice, json={
        "box_no": box_no, "item_no": "SHIP-1", "idem_key": _idem("rm")})
    assert r.status_code == 409

    # 发运成功，且重复发运被拒
    ship = _ship(client, auth.alice, box_no)
    assert ship.status_code == 200, ship.text
    assert ship.json()["shipment_no"]
    assert _ship(client, auth.alice, box_no).status_code == 409


def test_ship_requires_sealed(client, auth):
    t1 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "NS-1", 50, 50)
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    box_no = _apply(client, auth.alice, pj["id"]).json()["boxes"][0]["box_no"]
    _scan(client, auth.alice, box_no, "NS-1")
    # 未封箱不能发运
    assert _ship(client, auth.alice, box_no).status_code == 409


def test_unseal_allows_swap_then_reseal(client, auth):
    t1 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "SWAP-1", 50, 50)
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    box_no = _apply(client, auth.alice, pj["id"]).json()["boxes"][0]["box_no"]
    _scan(client, auth.alice, box_no, "SWAP-1")
    assert _seal(client, auth.alice, box_no).status_code == 200
    # 拆封 -> 可移除（换物先拆封登记再检验）
    r = client.post(f"/api/packing/boxes/{box_no}/unseal", headers=auth.alice)
    assert r.status_code == 200 and r.json()["status"] == "DRAFT"
    rm = client.post("/api/packing/remove", headers=auth.alice, json={
        "box_no": box_no, "item_no": "SWAP-1", "idem_key": _idem("rm")})
    assert rm.status_code == 200 and rm.json()["was_scanned"] is True


# ------------------------------------------------------------ 越界一厘米
def test_one_centimeter_out_of_bounds_rejected(client, auth):
    t1 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "EDGE-1", 100, 100)
    db = SessionLocal()
    w = db.get(Wallet, t1["wallet_id"])
    db.add(PackingBox(box_no="BOX-EDGE", wallet_id=w.id, status="DRAFT", price=10))
    db.commit()
    db.close()
    # 100×100 放 (1,0) 越界 1cm
    r = _scan(client, auth.alice, "BOX-EDGE", "EDGE-1", x=1, y=0)
    assert r.status_code == 422
    assert "越界" in r.json()["detail"] or "非法" in r.json()["detail"]
    # (0,0) 合法
    ok = _scan(client, auth.alice, "BOX-EDGE", "EDGE-1", x=0, y=0)
    assert ok.status_code == 200


def test_overlap_position_rejected(client, auth):
    t1 = _settled_item(client, auth.host)
    t2 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "OV-1", 60, 60)
    _register(client, auth.host, t2["auction_item_id"], "OV-2", 40, 40)
    db = SessionLocal()
    w = db.get(Wallet, t1["wallet_id"])
    db.add(PackingBox(box_no="BOX-OV", wallet_id=w.id, status="DRAFT", price=10))
    db.commit()
    db.close()
    assert _scan(client, auth.alice, "BOX-OV", "OV-1", x=0, y=0).status_code == 200
    # 与首件重叠
    r = _scan(client, auth.alice, "BOX-OV", "OV-2", x=10, y=10)
    assert r.status_code == 422
    # 共边不重叠的合法位置
    ok = _scan(client, auth.alice, "BOX-OV", "OV-2", x=60, y=0)
    assert ok.status_code == 200


# ------------------------------------------------------------ 尺寸更正
def test_dimension_correction_version_and_reflow(client, auth):
    t1 = _settled_item(client, auth.host)
    reg = _register(client, auth.host, t1["auction_item_id"], "DIM-1", 40, 40).json()
    # 旧版本更正被拒
    r = client.patch(f"/api/packing/items/{reg['id']}", headers=auth.host, json={
        "width": 50, "height": 50, "expected_version": reg["version"] - 1,
        "idem_key": _idem("dm")})
    assert r.status_code == 409
    # 正确版本可更正
    r = client.patch(f"/api/packing/items/{reg['id']}", headers=auth.host, json={
        "width": 50, "height": 50, "expected_version": reg["version"],
        "idem_key": _idem("dm")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["width"], body["height"]) == (50, 50)
    assert (body["prev_width"], body["prev_height"]) == (40, 40)


def test_dimension_correction_invalidates_old_plan(client, auth):
    """生成布局后尺寸被更正，再套用旧布局应被拒（旧稿与新尺寸不符）。"""
    t1 = _settled_item(client, auth.host)
    reg = _register(client, auth.host, t1["auction_item_id"], "STALE-1", 40, 40).json()
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    # 更正尺寸（无箱占用，合法）
    r = client.patch(f"/api/packing/items/{reg['id']}", headers=auth.host, json={
        "width": 90, "height": 90, "expected_version": reg["version"],
        "idem_key": _idem("dm")})
    assert r.status_code == 200
    applied = _apply(client, auth.alice, pj["id"])
    assert applied.status_code == 409  # 旧布局与新尺寸不符


def test_dimension_correction_blocked_when_sealed(client, auth):
    t1 = _settled_item(client, auth.host)
    reg = _register(client, auth.host, t1["auction_item_id"], "SEALDIM", 40, 40).json()
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    box_no = _apply(client, auth.alice, pj["id"]).json()["boxes"][0]["box_no"]
    _scan(client, auth.alice, box_no, "SEALDIM")
    _seal(client, auth.alice, box_no)
    # 实扫与封箱会推进实物版本，取当前版本再尝试更正
    current = next(i for i in client.get("/api/packing/items", headers=auth.alice).json()
                   if i["item_no"] == "SEALDIM")
    r = client.patch(f"/api/packing/items/{reg['id']}", headers=auth.host, json={
        "width": 30, "height": 30, "expected_version": current["version"],
        "idem_key": _idem("dm")})
    assert r.status_code == 409
    assert "拆封" in r.json()["detail"]


# ------------------------------------------------------------ 封后旧稿
def test_sealing_marks_source_plan_stale(client, auth):
    t1 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "STL-1", 50, 50)
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    box_no = _apply(client, auth.alice, pj["id"]).json()["boxes"][0]["box_no"]
    _scan(client, auth.alice, box_no, "STL-1")
    _seal(client, auth.alice, box_no)
    plans = client.get("/api/packing/plans", params={"wallet_id": t1["wallet_id"]},
                       headers=auth.alice).json()
    assert plans[0]["status"] == "STALE"
    # 旧稿不能再套用
    assert _apply(client, auth.alice, pj["id"]).status_code == 409


def test_apply_twice_rejected(client, auth):
    t1 = _settled_item(client, auth.host)
    _register(client, auth.host, t1["auction_item_id"], "TW-1", 50, 50)
    pj = _plan(client, auth.alice, t1["wallet_id"], strategy="shelf").json()
    assert _apply(client, auth.alice, pj["id"]).status_code == 200
    assert _apply(client, auth.alice, pj["id"]).status_code == 409


def test_infeasible_plan_cannot_apply(client, auth):
    ts = [_settled_item(client, auth.host) for _ in range(3)]
    for i, t in enumerate(ts):
        _register(client, auth.host, t["auction_item_id"], f"BIG-{i}", 60, 60)
    pj = _plan(client, auth.alice, ts[0]["wallet_id"], strategy="auto").json()
    assert pj["box_count"] == 3 and not pj["feasible"]
    assert _apply(client, auth.alice, pj["id"]).status_code == 422


# ------------------------------------------------------------ 演示数据
def test_demo_setup_creates_settled_items(client, auth):
    r = client.post("/api/packing/demo", headers=auth.host)
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(body["items"]) == 3
    assert {i["status"] for i in body["items"]} == {"REGISTERED"}
    # 演示物可正常出布局
    pj = _plan(client, auth.alice, body["wallet_id"], strategy="shelf").json()
    assert pj["box_count"] == 2
