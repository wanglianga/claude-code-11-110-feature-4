"""端到端业务流程：题目示例、隐藏限价、序号规则、流拍与资金对账。"""
import uuid

from app.db import SessionLocal
from app.models import Bid, Wallet


def _idem(prefix="k"):
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def _place(client, headers, item_id, price, version=None):
    payload = {"item_id": item_id, "max_price": price, "idem_key": _idem()}
    if version is not None:
        payload["expected_item_version"] = version
    return client.post("/api/bids", json=payload, headers=headers)


def test_textbook_example_end_to_end(client, auth):
    """起100增10：甲180乙150 -> 甲领先160；丙晚报180 -> 仍甲领先、价180。"""
    item = _item(client, auth.host)
    item_id = item["id"]

    r = _place(client, auth.alice, item_id, 180)
    assert r.status_code == 201, r.text
    alice_bid = r.json()
    r = _place(client, auth.bob, item_id, 150)
    assert r.status_code == 201, r.text

    detail = client.get(f"/api/items/{item_id}", headers=auth.alice).json()
    assert detail["leading_price"] == 160
    assert detail["leader_name"] == "甲的钱包"

    # 限价隐藏：乙的行情里看不到甲的限价
    bob_view = client.get(f"/api/items/{item_id}", headers=auth.bob).json()
    for b in bob_view["bids"]:
        if not b["is_mine"]:
            assert b["max_price"] is None
    # 主持人同样看不到他人限价
    host_view = client.get(f"/api/items/{item_id}", headers=auth.host).json()
    assert all(b["max_price"] is None for b in host_view["bids"])

    # 丙晚报 180
    r = _place(client, auth.carol, item_id, 180)
    assert r.status_code == 201, r.text
    detail = client.get(f"/api/items/{item_id}", headers=auth.alice).json()
    assert detail["leading_price"] == 180
    assert detail["leader_name"] == "甲的钱包"  # 同价序号小者仍领先

    # 冻结口径：各自冻结全部限价
    w = client.get("/api/wallet", headers=auth.alice).json()
    assert w["frozen_total"] == 180 and w["available"] == 1000 - 180
    w = client.get("/api/wallet", headers=auth.carol).json()
    assert w["frozen_total"] == 180

    # 截止结算：甲以 180 成交（乙150+10=160，丙同价序号靠后；最终二人以上价取 min(180,180)=180）
    _advance(client, auth.host, 700)
    detail = client.get(f"/api/items/{item_id}", headers=auth.alice).json()
    assert detail["status"] == "SETTLED"
    assert detail["sale_price"] == 180
    assert detail["winner_name"] == "甲的钱包"

    # 成交只扣成交价，退未用冻结；落选者全额释放
    wa = client.get("/api/wallet", headers=auth.alice).json()
    assert wa["balance"] == 1000 - 180 and wa["frozen_total"] == 0 and wa["available"] == 820
    wb = client.get("/api/wallet", headers=auth.bob).json()
    assert wb["balance"] == 1000 and wb["available"] == 1000
    wc = client.get("/api/wallet", headers=auth.carol).json()
    assert wc["balance"] == 1000 and wc["available"] == 1000

    # 同品只一成交号
    trades = client.get("/api/wallet/all-trades", headers=auth.host).json()
    item_trades = [t for t in trades if t["item_id"] == item_id]
    assert len(item_trades) == 1 and item_trades[0]["sale_price"] == 180

    _assert_ledger_consistent()


def test_bid_below_start_price_rejected(client, auth):
    item = _item(client, auth.host, start_price=100)
    r = _place(client, auth.alice, item["id"], 99)
    assert r.status_code == 422
    # 失败不报接受：无 ACTIVE 委托、无冻结
    db = SessionLocal()
    assert db.query(Bid).filter(Bid.status == "ACTIVE").count() == 0
    db.close()
    w = client.get("/api/wallet", headers=auth.alice).json()
    assert w["frozen_total"] == 0


def test_raise_keeps_seq_withdraw_rebid_new_seq(client, auth):
    item = _item(client, auth.host)
    bid = _place(client, auth.alice, item["id"], 120).json()
    first_seq = bid["accept_seq"]

    r = client.post(
        "/api/bids/raise",
        json={"bid_id": bid["id"], "new_max_price": 160,
              "idem_key": _idem(), "expected_bid_version": bid["version"]},
        headers=auth.alice,
    )
    assert r.status_code == 200, r.text
    assert r.json()["accept_seq"] == first_seq  # 提价保留序号
    assert r.json()["max_price"] == 160

    # 撤回后重报取新序号
    r = client.post(
        "/api/bids/withdraw",
        json={"bid_id": bid["id"], "idem_key": _idem(),
              "expected_bid_version": r.json()["version"]},
        headers=auth.alice,
    )
    assert r.status_code == 200
    w = client.get("/api/wallet", headers=auth.alice).json()
    assert w["frozen_total"] == 0  # 撤回即释放

    bid2 = _place(client, auth.alice, item["id"], 130).json()
    assert bid2["accept_seq"] > first_seq
    db = SessionLocal()
    active = db.query(Bid).filter(Bid.item_id == item["id"], Bid.status == "ACTIVE").all()
    assert len(active) == 1  # 一人一品只一份有效委托
    db.close()


def test_duplicate_active_bid_rejected(client, auth):
    item = _item(client, auth.host)
    assert _place(client, auth.alice, item["id"], 120).status_code == 201
    r = _place(client, auth.alice, item["id"], 130)
    assert r.status_code == 409


def test_unsold_when_no_active_bid(client, auth):
    item = _item(client, auth.host)
    # 报后撤回，截止时无有效委托 -> 流拍
    bid = _place(client, auth.alice, item["id"], 120).json()
    client.post(
        "/api/bids/withdraw",
        json={"bid_id": bid["id"], "idem_key": _idem(),
              "expected_bid_version": bid["version"]},
        headers=auth.alice,
    )
    _advance(client, auth.host, 700)
    detail = client.get(f"/api/items/{item['id']}", headers=auth.host).json()
    assert detail["status"] == "UNSOLD" and detail["sale_price"] is None
    w = client.get("/api/wallet", headers=auth.alice).json()
    assert w["balance"] == 1000 and w["available"] == 1000
    _assert_ledger_consistent()


def test_single_bidder_wins_at_start_price(client, auth):
    item = _item(client, auth.host, start_price=100, increment=10)
    _place(client, auth.dave, item["id"], 300)  # 丁钱包 500
    _advance(client, auth.host, 700)
    detail = client.get(f"/api/items/{item['id']}", headers=auth.host).json()
    assert detail["status"] == "SETTLED" and detail["sale_price"] == 100
    w = client.get("/api/wallet", headers=auth.dave).json()
    assert w["balance"] == 400  # 只扣成交价 100
    _assert_ledger_consistent()


def test_cross_item_frozen_cap(client, auth):
    """跨品总冻结不得超钱包：丁（500）两件各冻结 300/200，第三笔必拒。"""
    i1 = _item(client, auth.host, title="品一")
    i2 = _item(client, auth.host, title="品二")
    i3 = _item(client, auth.host, title="品三")
    assert _place(client, auth.dave, i1["id"], 300).status_code == 201
    assert _place(client, auth.dave, i2["id"], 200).status_code == 201
    r = _place(client, auth.dave, i3["id"], 100)  # 合规出价但可用积分为 0
    assert r.status_code == 409
    w = client.get("/api/wallet", headers=auth.dave).json()
    assert w["frozen_total"] == 500 and w["available"] == 0
    _assert_ledger_consistent()


# ---------------------------------------------------------------- 辅助
def _item(client, host_headers, **kw):
    from .conftest import make_item

    return make_item(client, host_headers, **kw)


def _advance(client, host_headers, seconds):
    r = client.post("/api/clock/advance", json={"seconds": seconds}, headers=host_headers)
    assert r.status_code == 200, r.text
    return r.json()


def _assert_ledger_consistent():
    """全局资金对账：钱包余额非负；可用 = 余额 - ACTIVE 冻结；FILLED 委托均回写成交价。"""
    db = SessionLocal()
    for wallet in db.query(Wallet).all():
        frozen = sum(
            f for (f,) in db.query(Bid.frozen_amount)
            .filter(Bid.wallet_id == wallet.id, Bid.status == "ACTIVE").all()
        )
        assert wallet.balance >= 0
        view_avail = wallet.balance - frozen
        assert view_avail >= 0
    filled = db.query(Bid).filter(Bid.status == "FILLED").all()
    for b in filled:
        assert b.filled_price is not None and b.filled_price <= b.max_price
    db.close()
