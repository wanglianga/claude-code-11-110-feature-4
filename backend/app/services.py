"""领域服务：委托受理、资金冻结、定价投影、截止结算与崩溃恢复。

并发策略（题目允许的第二种）：对拍品与钱包按统一锁序在同事务内提交——
固定加锁顺序为「拍品行 → 该品委托行 → 钱包行（按 id 升序）」，
钱包永远是最后获取的锁，因此不会形成等待环；拿锁冲突时重试并配合幂等键去重。
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from . import clock as clock_svc
from . import debug_hooks
from .config import get_settings
from .errors import DomainError
from .models import (
    AuctionItem,
    Bid,
    CrashPoint,
    IdempotencyRecord,
    SettlementAttempt,
    Wallet,
)
from .pricing import RankedBid, leading_price, rank_bids

logger = logging.getLogger("auction")

# 事务可重试的 PostgreSQL 状态码
RETRYABLE_SQLSTATES = {"55P03", "40001", "40P01"}  # lock_timeout / serialization / deadlock


# ---------------------------------------------------------------- 基础工具
def _set_local_lock_timeout(db: Session) -> None:
    ms = int(get_settings().lock_timeout_ms)
    db.execute(text(f"SET LOCAL lock_timeout = '{ms}ms'"))


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _hash_payload(scope: str, payload: dict) -> str:
    raw = scope + "|" + json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _next_accept_seq(db: Session) -> int:
    return int(db.execute(text("SELECT nextval('accept_seq_seq')")).scalar_one())


def _frozen_total(db: Session, wallet_id: int) -> int:
    return int(
        db.execute(
            text(
                "SELECT COALESCE(SUM(frozen_amount),0) FROM bids "
                "WHERE wallet_id = :w AND status = 'ACTIVE'"
            ),
            {"w": wallet_id},
        ).scalar_one()
    )


def _lock_item(db: Session, item_id: int) -> AuctionItem:
    item = (
        db.query(AuctionItem)
        .filter(AuctionItem.id == item_id)
        .with_for_update()
        .one_or_none()
    )
    if item is None:
        raise DomainError(404, "拍品不存在")
    return item


def _lock_wallet(db: Session, wallet_id: int) -> Wallet:
    wallet = (
        db.query(Wallet).filter(Wallet.id == wallet_id).with_for_update().one_or_none()
    )
    if wallet is None:
        raise DomainError(404, "钱包不存在")
    return wallet


def _assert_open_and_in_time(db: Session, item: AuctionItem) -> datetime:
    now_v = clock_svc.now(db)
    if item.status != "OPEN":
        raise DomainError(409, f"拍品已结束（{item.status}），不再接受委托")
    if now_v >= item.deadline:
        raise DomainError(409, "已过截止时间，委托被拒绝（系统先行结算）")
    return now_v


# ---------------------------------------------------------------- 幂等运行器
def replay_idempotent(db: Session, idem_key: str) -> IdempotencyRecord | None:
    return (
        db.query(IdempotencyRecord)
        .filter(IdempotencyRecord.idem_key == idem_key)
        .one_or_none()
    )


def run_transaction(db: Session, work, *, retries: int = 6, sleep_s: float = 0.02):
    """统一事务入口：提交、冲突重试。work 内禁止自行 commit。"""
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            _set_local_lock_timeout(db)
            result = work(db)
            db.commit()
            return result
        except DomainError:
            db.rollback()
            raise
        except OperationalError as exc:
            db.rollback()
            sqlstate = getattr(exc.orig, "sqlstate", None)
            last_error = exc
            if sqlstate in RETRYABLE_SQLSTATES and attempt < retries - 1:
                logger.warning("事务冲突(sqlstate=%s)，第 %d 次重试", sqlstate, attempt + 1)
                import time

                time.sleep(sleep_s * (attempt + 1))
                continue
            raise DomainError(409, "系统繁忙请重试（锁冲突超时）") from exc
        except IntegrityError as exc:
            db.rollback()
            last_error = exc
            if attempt < retries - 1:
                import time

                time.sleep(sleep_s * (attempt + 1))
                continue
            raise
        except Exception:
            db.rollback()
            raise
    raise last_error  # type: ignore[misc]


def run_idempotent(db: Session, scope: str, idem_key: str, payload: dict, work):
    """重复请求返回首次结果；同键不同载荷判冲突。

    work(db) 返回 (status_code, response_dict)。
    """
    request_hash = _hash_payload(scope, payload)
    existing = replay_idempotent(db, idem_key)
    if existing is not None:
        if existing.request_hash != request_hash:
            raise DomainError(409, "幂等键已用于不同请求")
        return existing.status_code, json.loads(existing.response_json), True

    def _txn(session: Session):
        # 并发同键：唯一约束兜底，触发重试后走回放分支
        record = replay_idempotent(session, idem_key)
        if record is not None:
            if record.request_hash != request_hash:
                raise DomainError(409, "幂等键已用于不同请求")
            return record.status_code, json.loads(record.response_json), True
        status_code, response = work(session)
        session.add(
            IdempotencyRecord(
                idem_key=idem_key,
                scope=scope,
                request_hash=request_hash,
                status_code=status_code,
                response_json=json.dumps(response, ensure_ascii=False, default=str),
            )
        )
        return status_code, response, False

    try:
        return run_transaction(db, _txn)
    except DomainError:
        # 并发同键：后到事务可能在幂等登记前先撞业务冲突（如唯一有效委托），
        # 此时首个事务大概率已提交，回查并回放其结果，保证重复请求得到同一应答。
        db.rollback()
        record = replay_idempotent(db, idem_key)
        if record is not None and record.request_hash == request_hash:
            return record.status_code, json.loads(record.response_json), True
        raise


# ---------------------------------------------------------------- 崩溃注入
def crash_hook(db: Session, name: str) -> None:
    settings = get_settings()
    if not settings.debug:
        return
    point = db.query(CrashPoint).filter(CrashPoint.name == name).one_or_none()
    if point is not None and point.enabled and debug_hooks.fire_once(name):
        raise RuntimeError(f"注入崩溃点: {name}")


def pause_hook(name: str) -> None:
    """提交前停滞点（不持锁语义由调用点保证：仍在事务内、行锁已持有）。"""
    if get_settings().debug:
        debug_hooks.wait_if_paused(name)


# ---------------------------------------------------------------- 委托受理
def place_bid(db: Session, wallet_id: int, item_id: int, max_price: int,
              expected_item_version: int | None, idem_key: str) -> dict:
    item = _lock_item(db, item_id)  # 锁序 1：拍品
    _assert_open_and_in_time(db, item)
    if expected_item_version is not None and expected_item_version != item.version:
        raise DomainError(409, "拍品资料已更新，请刷新页面后再提交（旧页提交被拒）")
    if max_price < item.start_price:
        raise DomainError(422, f"限价低于起价 {item.start_price}，已拒绝")

    duplicate = (
        db.query(Bid)
        .filter(Bid.item_id == item_id, Bid.wallet_id == wallet_id, Bid.status == "ACTIVE")
        .one_or_none()
    )
    if duplicate is not None:
        raise DomainError(409, "已有一份有效委托，请提价或先撤回")

    wallet = _lock_wallet(db, wallet_id)  # 锁序 2：钱包（永远最后加锁）
    frozen = _frozen_total(db, wallet_id)
    available = wallet.balance - frozen
    if max_price > available:
        raise DomainError(
            409,
            f"可用积分不足：需要冻结 {max_price}，当前可用 {available}（跨品总冻结不得超过钱包）",
        )

    seq = _next_accept_seq(db)
    bid = Bid(
        item_id=item_id,
        wallet_id=wallet_id,
        max_price=max_price,
        accept_seq=seq,
        status="ACTIVE",
        frozen_amount=max_price,
        idem_key=idem_key,
    )
    db.add(bid)
    db.flush()
    pause_hook("bid_before_commit")
    crash_hook(db, "bid_before_commit")
    return _bid_dict(bid)


def _lock_bid_in_item_order(db: Session, bid_id: int,
                            wallet_id: int) -> tuple[AuctionItem, Bid]:
    """统一锁序：先拍品，再该品委托行；并在此处做身份复核。"""
    peek = db.get(Bid, bid_id)
    if peek is None:
        raise DomainError(404, "委托不存在")
    if peek.wallet_id != wallet_id:
        raise DomainError(403, "只能操作本人委托")
    item = _lock_item(db, peek.item_id)  # 锁序 1：拍品
    bid = db.query(Bid).filter(Bid.id == bid_id).with_for_update().one()  # 锁序 2：委托行
    return item, bid


def raise_bid(db: Session, wallet_id: int, bid_id: int, new_max_price: int,
              expected_bid_version: int) -> dict:
    item, old = _lock_bid_in_item_order(db, bid_id, wallet_id)
    # 锁内复核版本，杜绝并发提价互相覆盖与旧页提交
    if expected_bid_version != old.version:
        raise DomainError(409, "委托已变更，请刷新页面后再提交（旧页提交被拒）")
    if old.status != "ACTIVE":
        raise DomainError(409, f"委托当前状态 {old.status}，不可提价")
    _assert_open_and_in_time(db, item)
    if new_max_price <= old.max_price:
        raise DomainError(422, f"提价必须高于原限价 {old.max_price}")

    wallet = _lock_wallet(db, wallet_id)  # 锁序 3：钱包
    frozen = _frozen_total(db, wallet_id)  # 含本原委托的旧冻结
    available = wallet.balance - frozen
    delta = new_max_price - old.max_price
    if delta > available:
        raise DomainError(
            409,
            f"可用积分不足：追加冻结需 {delta}，当前可用 {available}",
        )

    old.max_price = new_max_price
    old.frozen_amount = new_max_price
    old.version += 1
    # 接受序号保持不变（提价保留接受序号）
    db.flush()
    return _bid_dict(old)


def withdraw_bid(db: Session, wallet_id: int, bid_id: int,
                 expected_bid_version: int) -> dict:
    item, old = _lock_bid_in_item_order(db, bid_id, wallet_id)
    if expected_bid_version != old.version:
        raise DomainError(409, "委托已变更，请刷新页面后再提交（旧页提交被拒）")
    if old.status != "ACTIVE":
        raise DomainError(409, f"委托当前状态 {old.status}，无需撤回")
    _assert_open_and_in_time(db, item)  # 撤回撞截止 -> 拒绝并交由结算
    old.status = "WITHDRAWN"
    old.version += 1
    db.flush()
    # 释放即时生效：可用积分只统计 ACTIVE 冻结
    return _bid_dict(old)


# ---------------------------------------------------------------- 拍品
def create_item(db: Session, payload: dict) -> dict:
    now_v = clock_svc.now(db)
    item = AuctionItem(
        title=payload["title"],
        description=payload.get("description", ""),
        start_price=payload["start_price"],
        increment=payload["increment"],
        deadline=now_v + timedelta(seconds=payload["duration_seconds"]),
        status="OPEN",
        version=1,
    )
    db.add(item)
    db.flush()
    return item_dict(db, item, viewer_wallet_id=None)


def update_item(db: Session, item_id: int, payload: dict) -> dict:
    item = _lock_item(db, item_id)
    if item.status != "OPEN":
        raise DomainError(409, "拍品已结束，不可修改")
    if payload.get("version") != item.version:
        raise DomainError(409, "拍品资料已更新，请刷新主持台（旧页提交被拒）")
    price_fields = {"start_price", "increment", "deadline"}
    changing_price = any(payload.get(k) is not None for k in price_fields)
    if changing_price:
        active_count = (
            db.query(Bid)
            .filter(Bid.item_id == item_id, Bid.status == "ACTIVE")
            .count()
        )
        if active_count > 0:
            raise DomainError(409, "已有有效委托时不可调整起价/增幅/截止")
    for field in ("title", "description", "start_price", "increment", "deadline"):
        value = payload.get(field)
        if value is not None:
            setattr(item, field, value)
    item.version += 1
    db.flush()
    return item_dict(db, item, viewer_wallet_id=None)


# ---------------------------------------------------------------- 结算（可恢复两阶段）
def settle_due_items(db: Session) -> list[dict]:
    """扫描所有到期拍品：先结算再拒新报的服务端保证。"""
    now_v = clock_svc.now(db)
    due = (
        db.query(AuctionItem)
        .filter(AuctionItem.status.in_(["OPEN", "SETTLING"]), AuctionItem.deadline <= now_v)
        .order_by(AuctionItem.id)
        .all()
    )
    results = []
    for item in due:
        results.append(settle_item(db, item.id))
    return [r for r in results if r is not None]


def settle_item(db: Session, item_id: int) -> dict | None:
    """结算入口，自动区分「准备」与「中断恢复」。

    阶段一（独立事务 PREPARED）：锁拍品 → 定价 → 标记输赢 → 赢家扣款一次。
    阶段二（独立事务 COMMITTED）：拍品置终态、回写成交信息。
    任一点崩溃都可重入：PREPARED 已持久化则只做阶段二，绝不重复扣款。
    """
    # 阶段二：恢复或正常收尾
    finishing = _try_finalize(db, item_id)
    if finishing is not None:
        return finishing

    # 阶段一：准备
    prepared = _prepare(db, item_id)
    if prepared is None:
        return None  # 未到期

    # 阶段一提交后立刻做阶段二（同一请求内）；若进程在此刻崩溃，
    # 下次 sweep/请求凭 PREPARED 台账走 _try_finalize 恢复。
    return _try_finalize(db, item_id)


def _prepare(db: Session, item_id: int) -> SettlementAttempt | None:
    def _work(session: Session):
        item = (
            session.query(AuctionItem)
            .filter(AuctionItem.id == item_id)
            .with_for_update()
            .one_or_none()
        )
        if item is None:
            raise DomainError(404, "拍品不存在")
        now_v = clock_svc.now(session)
        if item.status == "SETTLING":
            return None  # 另一会话已完成 PREPARED，交给 finalize
        if item.status != "OPEN":
            return None
        if now_v < item.deadline:
            return None  # 未到期

        active_bids = (
            session.query(Bid)
            .filter(Bid.item_id == item_id, Bid.status == "ACTIVE")
            .with_for_update()
            .order_by(Bid.id)
            .all()
        )

        winner_bid_id: int | None = None
        sale_price: int | None = None
        if active_bids:
            ranked = rank_bids(
                [RankedBid(b.id, b.wallet_id, b.max_price, b.accept_seq) for b in active_bids]
            )
            winner_bid = next(b for b in active_bids if b.id == ranked[0].bid_id)
            sale_price = leading_price(
                item.start_price,
                item.increment,
                [RankedBid(b.id, b.wallet_id, b.max_price, b.accept_seq) for b in active_bids],
            )
            winner_bid_id = winner_bid.id

            # 钱包按 id 升序逐个加锁（统一锁序），冻结释放与扣款同事务
            wallet_ids = sorted({b.wallet_id for b in active_bids})
            wallets = {wid: _lock_wallet(session, wid) for wid in wallet_ids}
            for bid in active_bids:
                if bid.id == winner_bid_id:
                    bid.status = "FILLED"
                    bid.filled_price = sale_price
                    bid.filled_at = now_v
                    winner_wallet = wallets[bid.wallet_id]
                    # 只扣成交价；其限价冻结因状态离开 ACTIVE 自动释放未用部分
                    winner_wallet.balance -= sale_price
                else:
                    bid.status = "LOST"  # 落选即释放冻结
                bid.version += 1

        attempt = SettlementAttempt(
            item_id=item_id,
            phase="PREPARED",
            winner_bid_id=winner_bid_id,
            sale_price=sale_price,
            note="prepared" if active_bids else "no active bid -> unsold",
        )
        session.add(attempt)
        session.flush()
        item.status = "SETTLING"
        item.version += 1
        crash_hook(session, "settle_after_prepare")  # 崩溃：本事务回滚，整体可重做
        return attempt

    return run_transaction(db, _work)


def _try_finalize(db: Session, item_id: int) -> dict | None:
    def _work(session: Session):
        item = (
            session.query(AuctionItem)
            .filter(AuctionItem.id == item_id)
            .with_for_update()
            .one_or_none()
        )
        if item is None or item.status != "SETTLING":
            return None
        attempt = (
            session.query(SettlementAttempt)
            .filter(
                SettlementAttempt.item_id == item_id,
                SettlementAttempt.phase == "PREPARED",
            )
            .order_by(SettlementAttempt.id.desc())
            .with_for_update()
            .first()
        )
        if attempt is None:
            return None
        now_v = clock_svc.now(session)
        if attempt.winner_bid_id is None:
            item.status = "UNSOLD"
            item.winner_bid_id = None
            item.sale_price = None
        else:
            winner_bid = session.get(Bid, attempt.winner_bid_id)
            item.status = "SETTLED"
            item.winner_bid_id = winner_bid.id
            item.sale_price = attempt.sale_price
            # 成交单时间戳以阶段一为准，此处只补拍品收口
            winner_bid.filled_at = winner_bid.filled_at or now_v
        item.settled_at = now_v
        item.version += 1
        attempt.phase = "COMMITTED"
        attempt.finished_at = now_v
        crash_hook(session, "settle_after_finalize")
        session.flush()
        return _settlement_view(session, item, attempt)

    return run_transaction(db, _work)


def _settlement_view(db: Session, item: AuctionItem, attempt: SettlementAttempt) -> dict:
    view = {
        "item_id": item.id,
        "item_title": item.title,
        "status": item.status,
        "settlement_attempt_id": attempt.id,
        "sale_price": item.sale_price,
        "winner_bid_id": item.winner_bid_id,
        "winner_wallet_id": None,
        "wallet_name": None,
        "filled_at": item.settled_at.isoformat() if item.settled_at else None,
    }
    if item.winner_bid_id is not None:
        winner = db.get(Bid, item.winner_bid_id)
        wallet = db.get(Wallet, winner.wallet_id)
        view["winner_wallet_id"] = wallet.id
        view["wallet_name"] = wallet.name
    return view


# ---------------------------------------------------------------- 投影
def _bid_dict(bid: Bid) -> dict:
    return {
        "id": bid.id,
        "item_id": bid.item_id,
        "wallet_id": bid.wallet_id,
        "max_price": bid.max_price,
        "accept_seq": bid.accept_seq,
        "status": bid.status,
        "frozen_amount": bid.frozen_amount,
        "version": bid.version,
        "filled_price": bid.filled_price,
        "filled_at": bid.filled_at.isoformat() if bid.filled_at else None,
    }


def item_dict(db: Session, item: AuctionItem, viewer_wallet_id: int | None) -> dict:
    bids = (
        db.query(Bid)
        .filter(Bid.item_id == item.id)
        .order_by(Bid.accept_seq)
        .all()
    )
    active = [b for b in bids if b.status == "ACTIVE"]
    ranked_input = [RankedBid(b.id, b.wallet_id, b.max_price, b.accept_seq) for b in active]
    lead_price = leading_price(item.start_price, item.increment, ranked_input)
    ordered = rank_bids(ranked_input)
    leader_id = ordered[0].bid_id if ordered else None

    bid_views = []
    for b in bids:
        is_mine = viewer_wallet_id is not None and b.wallet_id == viewer_wallet_id
        bid_views.append(
            {
                "bid_id": b.id,
                "wallet_id": b.wallet_id,
                "wallet_name": db.get(Wallet, b.wallet_id).name,
                "accept_seq": b.accept_seq,
                "status": b.status,
                "is_mine": is_mine,
                # 隐藏限价：只有委托人本人能看到自己的限价；主持人也看不到他人限价
                "max_price": b.max_price if is_mine else None,
            }
        )

    winner_name = None
    winner_wallet_id = None
    if item.winner_bid_id is not None:
        winner = db.get(Bid, item.winner_bid_id)
        winner_wallet_id = winner.wallet_id
        winner_name = db.get(Wallet, winner.wallet_id).name

    return {
        "id": item.id,
        "title": item.title,
        "description": item.description,
        "start_price": item.start_price,
        "increment": item.increment,
        "deadline": item.deadline.isoformat() if item.deadline else None,
        "status": item.status,
        "version": item.version,
        "leading_price": lead_price,
        "leader_wallet_id": db.get(Bid, leader_id).wallet_id if leader_id else None,
        "leader_name": (
            db.get(Wallet, db.get(Bid, leader_id).wallet_id).name if leader_id else None
        ),
        "active_bid_count": len(active),
        "winner_wallet_id": winner_wallet_id,
        "winner_name": winner_name,
        "sale_price": item.sale_price,
        "settled_at": item.settled_at.isoformat() if item.settled_at else None,
        "bids": bid_views,
    }


def list_items(db: Session, viewer_wallet_id: int | None) -> list[dict]:
    items = db.query(AuctionItem).order_by(AuctionItem.id).all()
    return [item_dict(db, it, viewer_wallet_id) for it in items]


def wallet_view(db: Session, wallet_id: int) -> dict:
    wallet = db.get(Wallet, wallet_id)
    if wallet is None:
        raise DomainError(404, "钱包不存在")
    frozen = _frozen_total(db, wallet_id)
    return {
        "id": wallet.id,
        "name": wallet.name,
        "balance": wallet.balance,
        "frozen_total": frozen,
        "available": wallet.balance - frozen,
        "is_host": wallet.is_host,
    }


def frozen_rows(db: Session, wallet_id: int) -> list[dict]:
    rows = db.execute(
        text(
            """
            SELECT b.id AS bid_id, b.item_id, i.title AS item_title,
                   b.frozen_amount, b.accept_seq, b.status
            FROM bids b JOIN auction_items i ON i.id = b.item_id
            WHERE b.wallet_id = :w AND b.status = 'ACTIVE'
            ORDER BY b.accept_seq
            """
        ),
        {"w": wallet_id},
    ).mappings().all()
    return [dict(r) for r in rows]


def trade_rows(db: Session, wallet_id: int | None = None) -> list[dict]:
    q = text(
        """
        SELECT i.id AS item_id, i.title AS item_title, b.id AS bid_id,
               b.wallet_id, w.name AS wallet_name, b.filled_price AS sale_price,
               b.filled_at, sa.id AS settlement_attempt_id
        FROM auction_items i
        JOIN bids b ON b.id = i.winner_bid_id
        JOIN wallets w ON w.id = b.wallet_id
        JOIN settlement_attempts sa
          ON sa.item_id = i.id AND sa.phase = 'COMMITTED'
        WHERE i.status = 'SETTLED'
        """
        + (" AND b.wallet_id = :w " if wallet_id is not None else "")
        + " ORDER BY i.id"
    )
    params = {"w": wallet_id} if wallet_id is not None else {}
    rows = db.execute(q, params).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["filled_at"] = d["filled_at"].isoformat() if d["filled_at"] else None
        out.append(d)
    return out


def list_trades_all(db: Session) -> list[dict]:
    return trade_rows(db, None)
