"""并发与可靠性：统一锁序、300 钱包 180+150、停滞锁竞争、幂等、崩溃恢复、旧页与撞截止。"""
import threading
import uuid

import pytest
from sqlalchemy import text

from app import debug_hooks, services
from app.db import SessionLocal
from app.models import AuctionItem, Bid, CrashPoint, SettlementAttempt, Wallet

from .test_bids_flow import _advance, _idem, _item, _place


# ------------------------------------------------------------ 资金并发
def test_wallet_300_concurrent_180_and_150_never_freezes_330(client, auth):
    """余额 300 的钱包同时报 180 与 150（不同品）：恰一笔成功，绝不可能冻结 330。"""
    db = SessionLocal()
    dave = db.query(Wallet).filter(Wallet.name == "丁的钱包").one()
    dave.balance = 300
    db.commit()
    db.close()

    i1 = _item(client, auth.host, title="并发品一")
    i2 = _item(client, auth.host, title="并发品二")

    barrier = threading.Barrier(2)
    results: list[int] = []
    results_lock = threading.Lock()

    def worker(item_id):
        barrier.wait()
        r = _place(client, auth.dave, item_id, 180 if item_id == i1["id"] else 150)
        with results_lock:
            results.append(r.status_code)

    t1 = threading.Thread(target=worker, args=(i1["id"],))
    t2 = threading.Thread(target=worker, args=(i2["id"],))
    t1.start(); t2.start(); t1.join(); t2.join()

    assert sorted(results) == [201, 409]  # 一成一拒
    w = client.get("/api/wallet", headers=auth.dave).json()
    assert w["frozen_total"] in (180, 150)
    assert w["frozen_total"] <= 300 and w["available"] >= 0
    db = SessionLocal()
    active = db.query(Bid).filter(Bid.wallet_id == w["id"], Bid.status == "ACTIVE").all()
    assert len(active) == 1  # 没有第二份冻结
    db.close()


def test_parallel_different_items_and_wallets_both_proceed(client, auth):
    """无关交易（不同拍品、不同钱包）可并行：L1 停滞期间 L3 照常完成。"""
    i1 = _item(client, auth.host, title="锁序品一")
    i2 = _item(client, auth.host, title="锁序品二")
    debug_hooks.arm_pause("bid_before_commit")

    errors = []

    def l1():
        r = _place(client, auth.alice, i1["id"], 120)
        if r.status_code != 201:
            errors.append(("L1", r.status_code, r.text))

    t1 = threading.Thread(target=l1)
    t1.start()

    # 等 L1 进入停滞点（持锁未提交）；轮询窗口控制在 2 秒内，远小于 lock_timeout
    db = SessionLocal()
    for _ in range(40):
        held = db.execute(
            text("SELECT count(*) FROM pg_locks l JOIN pg_class c ON c.oid=l.relation "
                 "WHERE c.relname='wallets' AND l.mode='RowExclusiveLock'")
        ).scalar_one()
        if held >= 1:
            break
        import time; time.sleep(0.05)
    db.close()

    # L2 同品异钱包：必须等 L1，停滞期间不能完成
    l2_done = threading.Event()

    def l2():
        r = _place(client, auth.bob, i1["id"], 130)
        if r.status_code != 201:
            errors.append(("L2", r.status_code, r.text))
        l2_done.set()

    t2 = threading.Thread(target=l2)
    t2.start()
    assert not l2_done.wait(timeout=1.0), "L2 不应在 L1 提交前完成"

    # L3 不同品不同钱包：无锁冲突，可立即完成
    r = _place(client, auth.carol, i2["id"], 140)
    assert r.status_code == 201, r.text

    # 立刻放行 L1；L2 被唤醒后应在锁预算内完成
    debug_hooks.release_pause("bid_before_commit")
    t1.join(timeout=15); t2.join(timeout=15)
    assert l2_done.is_set()
    assert not errors
    # 顺序结果：L1 先获序号
    detail = client.get(f"/api/items/{i1['id']}", headers=auth.host).json()
    seqs = {b["wallet_name"]: b["accept_seq"] for b in detail["bids"]}
    assert seqs["甲的钱包"] < seqs["乙的钱包"]


def test_no_deadlock_under_mixed_contention(client, auth):
    """多线程交错争抢同品/同钱包：统一锁序下无死锁，全部得到确定结果。"""
    items = [_item(client, auth.host, title=f"争抢品{k}") for k in range(3)]
    barrier = threading.Barrier(6)
    statuses: list[int] = []
    slock = threading.Lock()

    def worker(who, item_id, price):
        barrier.wait()
        r = _place(client, who, item_id, price)
        with slock:
            statuses.append(r.status_code)

    threads = [
        threading.Thread(target=worker, args=(auth.alice, items[0]["id"], 110)),
        threading.Thread(target=worker, args=(auth.bob, items[0]["id"], 120)),
        threading.Thread(target=worker, args=(auth.carol, items[0]["id"], 130)),
        threading.Thread(target=worker, args=(auth.alice, items[1]["id"], 110)),
        threading.Thread(target=worker, args=(auth.bob, items[1]["id"], 120)),
        threading.Thread(target=worker, args=(auth.dave, items[2]["id"], 200)),
    ]
    for t in threads: t.start()
    for t in threads: t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)
    assert set(statuses) <= {201, 409}
    # 每个 (钱包, 品) 至多一份 ACTIVE
    db = SessionLocal()
    rows = db.execute(
        text("SELECT item_id, wallet_id, count(*) FROM bids "
             "WHERE status='ACTIVE' GROUP BY item_id, wallet_id HAVING count(*) > 1")
    ).all()
    assert rows == []
    db.close()


# ------------------------------------------------------------ 幂等
def test_duplicate_request_replays_first_acceptance(client, auth):
    item = _item(client, auth.host)
    key = _idem("same")
    payload = {"item_id": item["id"], "max_price": 150, "idem_key": key}
    r1 = client.post("/api/bids", json=payload, headers=auth.alice)
    r2 = client.post("/api/bids", json=payload, headers=auth.alice)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"]  # 同一委托，未重复受理
    db = SessionLocal()
    assert db.query(Bid).filter(Bid.idem_key == key).count() == 1
    db.close()


def test_concurrent_same_idem_key_single_acceptance(client, auth):
    item = _item(client, auth.host)
    key = _idem("race")
    payload = {"item_id": item["id"], "max_price": 150, "idem_key": key}
    barrier = threading.Barrier(2)
    codes = []
    clock_ = threading.Lock()

    def worker():
        barrier.wait()
        r = client.post("/api/bids", json=payload, headers=auth.alice)
        with clock_:
            codes.append(r.status_code)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads: t.start()
    for t in threads: t.join(timeout=30)
    assert codes == [201, 201]
    db = SessionLocal()
    assert db.query(Bid).filter(Bid.idem_key == key).count() == 1
    db.close()


def test_same_idem_key_different_payload_rejected(client, auth):
    item = _item(client, auth.host)
    key = _idem("conflict")
    r1 = client.post("/api/bids",
                     json={"item_id": item["id"], "max_price": 150, "idem_key": key},
                     headers=auth.alice)
    assert r1.status_code == 201
    r2 = client.post("/api/bids",
                     json={"item_id": item["id"], "max_price": 160, "idem_key": key},
                     headers=auth.alice)
    assert r2.status_code == 409


# ------------------------------------------------------------ 崩溃恢复
def test_settle_crash_between_prepare_and_finalize_charges_once(client, auth):
    """阶段一已提交后进程中断：恢复只做收口，扣款仅一次。"""
    item = _item(client, auth.host)
    bid = _place(client, auth.alice, item["id"], 180).json()
    _place(client, auth.bob, item["id"], 150)
    _advance(client, auth.host, 700)  # 触发路由内结算，但先手动制造中断场景：

    db = SessionLocal()
    # 重置为 OPEN 后仅执行阶段一，模拟「准备完成、收口前崩溃」
    row = db.get(AuctionItem, item["id"])
    row.status = "OPEN"
    row.sale_price = None
    row.winner_bid_id = None
    db.query(Bid).filter(Bid.item_id == item["id"]).update(
        {Bid.status: "ACTIVE", Bid.filled_price: None, Bid.filled_at: None}
    )
    db.query(SettlementAttempt).filter(SettlementAttempt.item_id == item["id"]).delete()
    alice = db.query(Wallet).filter(Wallet.id == bid["wallet_id"]).one()
    alice.balance = 1000  # 复原余额重新演练
    db.commit(); db.close()

    prep_db = SessionLocal()
    attempt = services._prepare(prep_db, item["id"])
    assert attempt is not None and attempt.phase == "PREPARED"
    prep_db.close()

    # 模拟进程重启：新会话恢复结算
    rec_db = SessionLocal()
    view = services.settle_item(rec_db, item["id"])
    rec_db.close()
    assert view["status"] == "SETTLED" and view["sale_price"] == 160

    db = SessionLocal()
    alice = db.query(Wallet).filter(Wallet.id == bid["wallet_id"]).one()
    assert alice.balance == 1000 - 160  # 只扣一次成交价
    committed = db.query(SettlementAttempt).filter(
        SettlementAttempt.item_id == item["id"],
        SettlementAttempt.phase == "COMMITTED",
    ).count()
    assert committed == 1  # 同品只一成交号
    db.close()


def test_finalize_crash_is_reentrant_and_single_charge(client, auth):
    """收口阶段崩溃：PREPARED 台账保留，重入收口且不重复扣款。"""
    item = _item(client, auth.host)
    _place(client, auth.alice, item["id"], 180)
    _place(client, auth.bob, item["id"], 150)
    _advance(client, auth.host, 700)

    db = SessionLocal()
    row = db.get(AuctionItem, item["id"])
    row.status = "OPEN"; row.sale_price = None; row.winner_bid_id = None
    db.query(Bid).filter(Bid.item_id == item["id"]).update(
        {Bid.status: "ACTIVE", Bid.filled_price: None, Bid.filled_at: None}
    )
    db.query(SettlementAttempt).filter(SettlementAttempt.item_id == item["id"]).delete()
    db.query(Wallet).update({Wallet.balance: 1000})
    db.commit(); db.close()

    prep_db = SessionLocal()
    services._prepare(prep_db, item["id"])
    prep_db.close()
    bal_db = SessionLocal()
    balance_after_prepare = bal_db.query(Wallet).filter(Wallet.name == "甲的钱包").one().balance
    bal_db.close()

    crash_db = SessionLocal()
    crash_db.add(CrashPoint(name="settle_after_finalize", enabled=True, fired=False))
    crash_db.commit(); crash_db.close()

    rec_db = SessionLocal()
    with pytest.raises(RuntimeError):
        services.settle_item(rec_db, item["id"])  # 收口崩溃，事务回滚
    rec_db.close()

    rec_db2 = SessionLocal()
    view = services.settle_item(rec_db2, item["id"])  # 重入恢复
    rec_db2.close()
    assert view["status"] == "SETTLED"

    db = SessionLocal()
    alice = db.query(Wallet).filter(Wallet.name == "甲的钱包").one()
    assert alice.balance == balance_after_prepare  # 未二次扣款
    db.close()


def test_bid_crash_before_commit_leaves_nothing(client, auth):
    """受理在提交前崩溃：失败不报接受，同键重试只产生一份委托。"""
    item = _item(client, auth.host)
    db = SessionLocal()
    db.add(CrashPoint(name="bid_before_commit", enabled=True, fired=False))
    db.commit(); db.close()

    key = _idem("crash")
    r = client.post("/api/bids",
                    json={"item_id": item["id"], "max_price": 150, "idem_key": key},
                    headers=auth.alice)
    assert r.status_code == 500

    db = SessionLocal()
    assert db.query(Bid).count() == 0  # 无委托、无冻结残留
    db.close()

    r = client.post("/api/bids",
                    json={"item_id": item["id"], "max_price": 150, "idem_key": key},
                    headers=auth.alice)
    assert r.status_code == 201
    db = SessionLocal()
    assert db.query(Bid).filter(Bid.idem_key == key).count() == 1
    db.close()


# ------------------------------------------------------------ 旧页/余额/撞截止
def test_raise_insufficient_balance_rejected_without_change(client, auth):
    item = _item(client, auth.host)
    db = SessionLocal()
    db.query(Wallet).filter(Wallet.name == "丁的钱包").update({Wallet.balance: 500})
    db.commit(); db.close()
    bid = _place(client, auth.dave, item["id"], 480).json()
    r = client.post(
        "/api/bids/raise",
        json={"bid_id": bid["id"], "new_max_price": 501,
              "idem_key": _idem(), "expected_bid_version": bid["version"]},
        headers=auth.dave,
    )
    assert r.status_code == 409
    db = SessionLocal()
    row = db.get(Bid, bid["id"])
    assert row.max_price == 480 and row.version == bid["version"]  # 原委托不变
    db.close()


def test_stale_page_submissions_rejected(client, auth):
    item = _item(client, auth.host)
    bid = _place(client, auth.alice, item["id"], 120).json()
    # 先提价，版本号前进
    r = client.post("/api/bids/raise",
                    json={"bid_id": bid["id"], "new_max_price": 140,
                          "idem_key": _idem(), "expected_bid_version": bid["version"]},
                    headers=auth.alice)
    assert r.status_code == 200
    # 旧页仍用 version=1 撤回 -> 拒绝
    r = client.post("/api/bids/withdraw",
                    json={"bid_id": bid["id"], "idem_key": _idem(),
                          "expected_bid_version": bid["version"]},
                    headers=auth.alice)
    assert r.status_code == 409

    # 拍品版本旧页：主持台改标题后，旧 expected_item_version 被拒
    r = client.patch(f"/api/items/{item['id']}",
                     json={"title": "新标题", "version": item["version"]},
                     headers=auth.host)
    assert r.status_code == 200
    r = _place(client, auth.bob, item["id"], 110, version=item["version"])
    assert r.status_code == 409


def test_withdraw_and_new_bid_at_deadline(client, auth):
    """截止后：撤回撞截止被拒，新报被拒，结算先行且只成交一次。"""
    item = _item(client, auth.host, duration_seconds=60)
    bid = _place(client, auth.alice, item["id"], 180).json()
    _place(client, auth.bob, item["id"], 150)
    _advance(client, auth.host, 61)  # 到点，后台/路由先结算

    r = client.post("/api/bids/withdraw",
                    json={"bid_id": bid["id"], "idem_key": _idem(),
                          "expected_bid_version": bid["version"]},
                    headers=auth.alice)
    assert r.status_code == 409
    r = _place(client, auth.carol, item["id"], 200)
    assert r.status_code == 409

    detail = client.get(f"/api/items/{item['id']}", headers=auth.host).json()
    assert detail["status"] == "SETTLED" and detail["sale_price"] == 160
    trades = [t for t in client.get("/api/wallet/all-trades", headers=auth.host).json()
              if t["item_id"] == item["id"]]
    assert len(trades) == 1
