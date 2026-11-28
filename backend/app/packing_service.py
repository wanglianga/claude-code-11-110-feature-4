"""打包交付站领域服务。

对应题目约束的落地方式：
- 实物登记：只能由一条 **已成交（SETTLED）** 交易登记，带成交单归属与唯一物品号；
  出价/委托记录不能当实物，扫码只认物品号。
- 平面单层：只存 (x,y,w,h)；不可旋转（沿用登记尺寸）、不可堆叠（单层）。
- 几何校验：可共边不可重叠，越界 1cm 即拒绝；冲突一律 409/422 且不改动数据。
- 只能同买方合装：箱的买方来自登记归属，扫码时复核 `item.wallet_id == box.wallet_id`。
- 草稿不占实物：应用布局只生成 `scanned=False` 的草稿摆放，不改变实物状态；
  真正占用只在扫码后发生（`scanned=True`），并由部分唯一索引保证「一物只在一箱」。
- 封箱以实扫清单为准：存在未实扫的草稿即「漏扫」，拒绝封箱；封箱后清单冻结。
- 换物先拆封：`unseal` 回到 DRAFT 后才能改动，再重新扫码检验。
- 只有实扫且封箱清单可交运：`ship` 复核封箱哈希与全部实扫，重复发运被唯一约束拦截。

锁序统一为「箱 → 实物 → 摆放行」，与尺寸更正（实物 → 摆放行）不构成等待环。
"""
from __future__ import annotations

import hashlib
import json
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from . import packing as geo
from .config import get_settings
from .errors import DomainError
from .models import (
    AuctionItem,
    Bid,
    PackingBox,
    PackingBoxPlan,
    PackingEvent,
    PackingItem,
    PackingPlacement,
    PackingPlan,
    PackingShipment,
    SettlementAttempt,
    Wallet,
    utcnow,
)
from .services import run_idempotent, run_transaction


# ---------------------------------------------------------------- 小工具
def _box_no() -> str:
    return f"BOX-{uuid.uuid4().hex[:8].upper()}"


def _ship_no() -> str:
    return f"SHP-{uuid.uuid4().hex[:8].upper()}"


def _manifest_hash(rows: list[tuple[str, int, int, int, int]]) -> str:
    payload = [
        {"item_no": r[0], "x": r[1], "y": r[2], "w": r[3], "h": r[4]}
        for r in sorted(rows, key=lambda r: r[0])
    ]
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _event(session: Session, kind: str, wallet_id: int, *, box_id: int | None = None,
           item_id: int | None = None, detail: str = "") -> None:
    session.add(PackingEvent(kind=kind, wallet_id=wallet_id, box_id=box_id,
                             packing_item_id=item_id, detail=detail))


def _lock_box(session: Session, box_no: str) -> PackingBox:
    box = (
        session.query(PackingBox)
        .filter(PackingBox.box_no == box_no)
        .with_for_update()
        .one_or_none()
    )
    if box is None:
        raise DomainError(404, f"箱 {box_no} 不存在")
    return box


def _lock_item_by_no(session: Session, item_no: str) -> PackingItem:
    item = (
        session.query(PackingItem)
        .filter(PackingItem.item_no == item_no)
        .with_for_update()
        .one_or_none()
    )
    if item is None:
        raise DomainError(404, f"物品号 {item_no} 未登记，出价记录不能当实物在箱")
    return item


def _scanned_placement(session: Session, item_id: int) -> PackingPlacement | None:
    return (
        session.query(PackingPlacement)
        .filter(PackingPlacement.packing_item_id == item_id,
                PackingPlacement.scanned.is_(True))
        .one_or_none()
    )


def _box_dims() -> tuple[int, int]:
    s = get_settings()
    return s.pack_box_width, s.pack_box_height


# ---------------------------------------------------------------- 投影
def _placement_dicts(session: Session, box: PackingBox) -> list[dict]:
    rows = (
        session.query(PackingPlacement, PackingItem)
        .join(PackingItem, PackingItem.id == PackingPlacement.packing_item_id)
        .filter(PackingPlacement.box_id == box.id)
        .order_by(PackingPlacement.id)
        .all()
    )
    return [
        {
            "item_no": it.item_no,
            "x": pl.x,
            "y": pl.y,
            "w": pl.w,
            "h": pl.h,
            "scanned": pl.scanned,
            "scanned_at": pl.scanned_at,
        }
        for pl, it in rows
    ]


def box_dict(session: Session, box: PackingBox) -> dict:
    bw, bh = _box_dims()
    placements = _placement_dicts(session, box)
    scanned = [p for p in placements if p["scanned"]]
    geo_list = [geo.Placement(p["item_no"], p["x"], p["y"], p["w"], p["h"]) for p in scanned]
    free = geo.free_rectangles(geo_list, bw, bh)
    wallet = session.get(Wallet, box.wallet_id)
    return {
        "id": box.id,
        "box_no": box.box_no,
        "wallet_id": box.wallet_id,
        "wallet_name": wallet.name if wallet else "",
        "status": box.status,
        "price": box.price,
        "box_width": bw,
        "box_height": bh,
        "version": box.version,
        "manifest_hash": box.manifest_hash,
        "sealed_at": box.sealed_at,
        "shipped_at": box.shipped_at,
        "placements": placements,
        "free": free,
        "scanned_count": len(scanned),
        "total_count": len(placements),
    }


def item_dict(session: Session, item: PackingItem) -> dict:
    auction = session.get(AuctionItem, item.auction_item_id)
    wallet = session.get(Wallet, item.wallet_id)
    scanned = _scanned_placement(session, item.id)
    box_no = None
    if scanned is not None:
        box_no = session.get(PackingBox, scanned.box_id).box_no
    return {
        "id": item.id,
        "item_no": item.item_no,
        "auction_item_id": item.auction_item_id,
        "auction_title": auction.title if auction else None,
        "sale_price": auction.sale_price if auction else None,
        "wallet_id": item.wallet_id,
        "wallet_name": wallet.name if wallet else "",
        "width": item.width,
        "height": item.height,
        "status": item.status,
        "version": item.version,
        "prev_width": item.prev_width,
        "prev_height": item.prev_height,
        "box_no": box_no,
    }


def plan_dict(session: Session, plan: PackingPlan) -> dict:
    wallet = session.get(Wallet, plan.wallet_id)
    layout = json.loads(plan.layout_json)
    return {
        "id": plan.id,
        "wallet_id": plan.wallet_id,
        "wallet_name": wallet.name if wallet else "",
        "strategy": plan.strategy,
        "box_count": plan.box_count,
        "cost": plan.cost,
        "candidates": plan.candidates,
        "feasible": plan.feasible,
        "reason": plan.reason,
        "status": plan.status,
        "order": layout.get("order", []),
        "boxes": layout.get("boxes", []),
        "created_at": plan.created_at,
    }


# ---------------------------------------------------------------- 查询
def list_wallets(session: Session) -> list[dict]:
    rows = session.query(Wallet).filter(Wallet.is_host.is_(False)).order_by(Wallet.id).all()
    return [{"id": w.id, "name": w.name} for w in rows]


def list_settled_trades(session: Session) -> list[dict]:
    """已成交交易（带成交单），标记是否已在打包台登记。"""
    registered = {
        aid for (aid,) in session.query(PackingItem.auction_item_id).all()
    }
    rows = (
        session.query(AuctionItem, Bid, Wallet)
        .join(Bid, Bid.id == AuctionItem.winner_bid_id)
        .join(Wallet, Wallet.id == Bid.wallet_id)
        .filter(AuctionItem.status == "SETTLED")
        .order_by(AuctionItem.id)
        .all()
    )
    out = []
    for item, bid, wallet in rows:
        out.append({
            "item_id": item.id,
            "item_title": item.title,
            "wallet_id": wallet.id,
            "wallet_name": wallet.name,
            "sale_price": bid.filled_price if bid.filled_price is not None else item.sale_price,
            "filled_at": bid.filled_at or item.settled_at,
            "registered": item.id in registered,
        })
    return out


def list_items(session: Session, wallet_id: int | None = None) -> list[dict]:
    q = session.query(PackingItem).order_by(PackingItem.id)
    if wallet_id is not None:
        q = q.filter(PackingItem.wallet_id == wallet_id)
    return [item_dict(session, it) for it in q.all()]


def list_boxes(session: Session, wallet_id: int | None = None) -> list[dict]:
    q = session.query(PackingBox).order_by(PackingBox.id)
    if wallet_id is not None:
        q = q.filter(PackingBox.wallet_id == wallet_id)
    return [box_dict(session, b) for b in q.all()]


def list_plans(session: Session, wallet_id: int | None = None) -> list[dict]:
    q = session.query(PackingPlan).order_by(PackingPlan.id.desc())
    if wallet_id is not None:
        q = q.filter(PackingPlan.wallet_id == wallet_id)
    return [plan_dict(session, p) for p in q.all()]


def list_events(session: Session, wallet_id: int | None = None, limit: int = 100) -> list[dict]:
    q = session.query(PackingEvent).order_by(PackingEvent.id.desc())
    if wallet_id is not None:
        q = q.filter(PackingEvent.wallet_id == wallet_id)
    rows = q.limit(limit).all()
    return [
        {
            "id": e.id, "kind": e.kind, "wallet_id": e.wallet_id,
            "box_id": e.box_id, "packing_item_id": e.packing_item_id,
            "detail": e.detail, "created_at": e.created_at,
        }
        for e in rows
    ]


# ---------------------------------------------------------------- 登记 / 更正
def register_item(session: Session, *, auction_item_id: int, item_no: str,
                  width: int, height: int) -> dict:
    auction = session.get(AuctionItem, auction_item_id)
    if auction is None:
        raise DomainError(404, "成交单不存在")
    if auction.status != "SETTLED" or auction.winner_bid_id is None:
        raise DomainError(422, "只能由已成交交易登记实物（出价记录不能当实物）")
    winner = session.get(Bid, auction.winner_bid_id)
    if winner is None:
        raise DomainError(422, "成交归属缺失，无法登记")
    existing = (
        session.query(PackingItem).filter(PackingItem.item_no == item_no).one_or_none()
    )
    if existing is not None:
        raise DomainError(409, f"物品号 {item_no} 已存在，物品号必须唯一")
    if session.query(PackingItem).filter(
        PackingItem.auction_item_id == auction_item_id
    ).one_or_none() is not None:
        raise DomainError(409, "该成交单已登记过实物，不能重复登记")

    item = PackingItem(
        item_no=item_no,
        auction_item_id=auction_item_id,
        wallet_id=winner.wallet_id,
        width=width,
        height=height,
        status="REGISTERED",
    )
    session.add(item)
    session.flush()
    _event(session, "REGISTER", item.wallet_id, item_id=item.id,
           detail=f"登记物品 {item_no} {width}×{height}（成交单 #{auction_item_id}）")
    return item_dict(session, item)


def correct_dimension(session: Session, *, item_id: int, width: int, height: int,
                      expected_version: int) -> dict:
    item = (
        session.query(PackingItem)
        .filter(PackingItem.id == item_id)
        .with_for_update()
        .one_or_none()
    )
    if item is None:
        raise DomainError(404, "实物不存在")
    if item.version != expected_version:
        raise DomainError(409, "实物资料已更新，请刷新后再更正（旧页提交被拒）")
    if item.status in ("SEALED", "SHIPPED"):
        raise DomainError(409, "已封箱/已发运的实物不可更正尺寸，请先拆封登记再检验")

    placements = (
        session.query(PackingPlacement)
        .filter(PackingPlacement.packing_item_id == item_id)
        .with_for_update()
        .all()
    )
    # 逐箱复核：把本件尺寸替换为新值后，布局仍须合法（越界/重叠都拒绝）
    for pl in placements:
        box = session.get(PackingBox, pl.box_id)
        if box.status in ("SEALED", "SHIPPED"):
            raise DomainError(409, "实物所在箱已封箱/发运，请先拆封")
        siblings = (
            session.query(PackingPlacement)
            .filter(PackingPlacement.box_id == pl.box_id,
                    PackingPlacement.packing_item_id != item_id)
            .all()
        )
        bw, bh = _box_dims()
        candidate = [geo.Placement("self", pl.x, pl.y, width, height)]
        candidate += [geo.Placement("s", s.x, s.y, s.w, s.h) for s in siblings]
        err = geo.validate_layout(candidate, bw, bh)
        if err:
            raise DomainError(409, f"尺寸更正后放不下：{err}（请先拆封调整布局）")

    item.prev_width = item.width
    item.prev_height = item.height
    item.width = width
    item.height = height
    item.version += 1
    for pl in placements:
        pl.w = width
        pl.h = height
        pl.updated_at = utcnow()
    session.flush()
    _event(session, "CORRECT_DIM", item.wallet_id, item_id=item.id,
           detail=f"尺寸更正为 {width}×{height}")
    return item_dict(session, item)


# ---------------------------------------------------------------- 布局
def create_plan(session: Session, *, wallet_id: int, strategy: str) -> dict:
    wallet = session.get(Wallet, wallet_id)
    if wallet is None:
        raise DomainError(404, "买方钱包不存在")
    items = (
        session.query(PackingItem)
        .filter(PackingItem.wallet_id == wallet_id, PackingItem.status == "REGISTERED")
        .order_by(PackingItem.id)
        .all()
    )
    if not items:
        raise DomainError(422, "该买方当前没有待打包的实物（已入箱/已封箱的不再参与新布局）")

    s = get_settings()
    pack_items = [geo.PackItem(it.item_no, it.width, it.height) for it in items]
    result = geo.solve(
        pack_items,
        bw=s.pack_box_width, bh=s.pack_box_height,
        price=s.pack_price_per_box, max_boxes=s.pack_max_boxes, budget=s.pack_budget,
        strategy=strategy,
    )
    plan = PackingPlan(
        wallet_id=wallet_id,
        strategy=result.strategy,
        box_count=result.box_count,
        cost=result.cost,
        candidates=result.candidates,
        feasible=result.feasible,
        reason=result.reason,
        layout_json=json.dumps(result.as_dict(), ensure_ascii=False),
        status="PROPOSED",
    )
    session.add(plan)
    session.flush()
    _event(session, "PLAN", wallet_id,
           detail=(f"生成布局 {result.strategy}：{result.box_count} 箱 / {result.cost} 积分，"
                   f"候选量 {result.candidates}，可行={result.feasible}"))
    return plan_dict(session, plan)


def apply_plan(session: Session, *, plan_id: int) -> dict:
    plan = (
        session.query(PackingPlan)
        .filter(PackingPlan.id == plan_id)
        .with_for_update()
        .one_or_none()
    )
    if plan is None:
        raise DomainError(404, "布局不存在")
    if plan.status == "STALE":
        raise DomainError(409, "该布局已失效（相关箱已封箱或实物已变动），请重新生成布局")
    if plan.status == "APPLIED":
        raise DomainError(409, "该布局已应用过，不能重复生成草稿箱")
    if not plan.feasible:
        raise DomainError(422, f"布局不可行：{plan.reason or '超出箱数/费用上限'}")

    layout = json.loads(plan.layout_json)
    if layout.get("box_count", 0) > get_settings().pack_max_boxes:
        raise DomainError(422, "箱数超过上限，拒绝生成草稿")

    bw, bh = _box_dims()
    created: list[dict] = []
    for bin_layout in layout["boxes"]:
        box = PackingBox(box_no=_box_no(), wallet_id=plan.wallet_id, status="DRAFT",
                         price=get_settings().pack_price_per_box)
        session.add(box)
        session.flush()
        placements = bin_layout["placements"]
        # 先整体校验该箱布局仍合法（防止布局生成后尺寸被更正导致的“旧稿”）
        geo_list = [geo.Placement(p["key"], p["x"], p["y"], p["w"], p["h"])
                    for p in placements]
        err = geo.validate_layout(geo_list, bw, bh)
        if err:
            raise DomainError(409, f"旧布局与新尺寸不符：{err}，请重新生成布局")
        for p in placements:
            item = (
                session.query(PackingItem)
                .filter(PackingItem.item_no == p["key"])
                .with_for_update()
                .one_or_none()
            )
            if item is None or item.wallet_id != plan.wallet_id:
                raise DomainError(409, f"物品 {p['key']} 不属于该买方，布局已失效")
            if item.status != "REGISTERED":
                raise DomainError(409, f"物品 {p['key']} 已入箱/封箱，旧布局已失效")
            if _scanned_placement(session, item.id) is not None:
                raise DomainError(409, f"物品 {p['key']} 已被实扫入箱，不能重复占位")
            if (item.width, item.height) != (p["w"], p["h"]):
                raise DomainError(409, f"物品 {p['key']} 尺寸已变更，请重新生成布局")
            session.add(PackingPlacement(
                box_id=box.id, packing_item_id=item.id,
                x=p["x"], y=p["y"], w=p["w"], h=p["h"], scanned=False,
            ))
        session.add(PackingBoxPlan(box_id=box.id, plan_id=plan.id,
                                   box_index=bin_layout["index"]))
        created.append({"box_no": box.box_no, "index": bin_layout["index"]})

    # 同买方其它未封的布局建议作废，避免旧稿被再次套用
    session.query(PackingPlan).filter(
        PackingPlan.wallet_id == plan.wallet_id,
        PackingPlan.id != plan.id,
        PackingPlan.status.in_(["PROPOSED", "APPLIED"]),
    ).update({PackingPlan.status: "STALE"}, synchronize_session=False)

    plan.status = "APPLIED"
    plan.applied_at = utcnow()
    session.flush()
    _event(session, "APPLY", plan.wallet_id,
           detail=f"应用布局 #{plan.id}：生成 {len(created)} 个草稿箱")
    return {"plan_id": plan.id, "boxes": created}


# ---------------------------------------------------------------- 扫码入箱
def _candidate_position(session: Session, box: PackingBox, item: PackingItem,
                        exclude_item_id: int) -> tuple[int, int] | None:
    bw, bh = _box_dims()
    rows = (
        session.query(PackingPlacement)
        .filter(PackingPlacement.box_id == box.id,
                PackingPlacement.packing_item_id != exclude_item_id)
        .all()
    )
    placed = [geo.Placement("s", r.x, r.y, r.w, r.h) for r in rows]
    for cx, cy in geo._candidate_points(placed, bw, bh):
        if geo._fits(placed, geo.PackItem(item.item_no, item.width, item.height),
                     cx, cy, bw, bh):
            return cx, cy
    return None


def scan_into_box(session: Session, *, box_no: str, item_no: str,
                  x: int | None, y: int | None) -> dict:
    box = _lock_box(session, box_no)  # 锁序 1：箱
    if box.status != "DRAFT":
        raise DomainError(409, f"箱已{'封箱' if box.status == 'SEALED' else '发运'}，"
                               "封后清单不可改，换物请先拆封")
    item = _lock_item_by_no(session, item_no)  # 锁序 2：实物
    if item.wallet_id != box.wallet_id:
        raise DomainError(409, "只能同买方合装：该实物属于其他买方")

    # 已在其它箱实扫 -> 他箱领取，拒绝
    scanned = _scanned_placement(session, item.id)
    if scanned is not None and scanned.box_id != box.id:
        other = session.get(PackingBox, scanned.box_id)
        raise DomainError(409, f"该实物已被箱 {other.box_no} 实扫领取，不能重复入箱")
    if item.status in ("SEALED", "SHIPPED") and scanned is None:
        raise DomainError(409, f"实物状态 {item.status}，不可入箱")

    # 本箱内该件的摆放行（可能来自已应用布局的草稿）
    row = (
        session.query(PackingPlacement)
        .filter(PackingPlacement.box_id == box.id,
                PackingPlacement.packing_item_id == item.id)
        .with_for_update()
        .one_or_none()
    )

    # 若已在其它草稿箱有未实扫占位：草稿不占实物，扫码后清除它（实物只在此箱）
    session.query(PackingPlacement).filter(
        PackingPlacement.packing_item_id == item.id,
        PackingPlacement.box_id != box.id,
        PackingPlacement.scanned.is_(False),
    ).delete(synchronize_session=False)

    # 决定实扫坐标
    bx, by = _box_dims()
    if x is not None and y is not None:
        px, py = x, y
    elif row is not None:
        px, py = row.x, row.y
    else:
        pos = _candidate_position(session, box, item, item.id)
        if pos is None:
            raise DomainError(409, "该箱已无合法空位，请先调整/拆封布局")
        px, py = pos

    candidate = geo.Placement(item_no, px, py, item.width, item.height)
    siblings = (
        session.query(PackingPlacement)
        .filter(PackingPlacement.box_id == box.id,
                PackingPlacement.packing_item_id != item.id)
        .all()
    )
    check = [candidate] + [geo.Placement("s", s.x, s.y, s.w, s.h) for s in siblings]
    err = geo.validate_layout(check, bx, by)
    if err:
        raise DomainError(422, f"实扫位置非法：{err}")

    if row is None:
        row = PackingPlacement(box_id=box.id, packing_item_id=item.id,
                               x=px, y=py, w=item.width, h=item.height)
        session.add(row)
    else:
        row.x, row.y, row.w, row.h = px, py, item.width, item.height
        row.updated_at = utcnow()
    row.scanned = True
    row.scanned_at = utcnow()
    item.status = "PACKED"
    item.version += 1
    session.flush()
    _event(session, "SCAN", item.wallet_id, box_id=box.id, item_id=item.id,
           detail=f"实扫入箱 {box_no} 位置({px},{py}) {item.width}×{item.height}")
    return {
        "box_no": box_no, "item_no": item_no, "scanned": True,
        "x": px, "y": py, "w": item.width, "h": item.height,
        "item_status": item.status, "box_status": box.status,
    }


def remove_from_box(session: Session, *, box_no: str, item_no: str) -> dict:
    box = _lock_box(session, box_no)
    if box.status != "DRAFT":
        raise DomainError(409, "箱已封箱/发运，换物请先拆封登记再检验")
    item = _lock_item_by_no(session, item_no)
    if item.wallet_id != box.wallet_id:
        raise DomainError(409, "该实物不属于本箱买方")
    row = (
        session.query(PackingPlacement)
        .filter(PackingPlacement.box_id == box.id,
                PackingPlacement.packing_item_id == item.id)
        .with_for_update()
        .one_or_none()
    )
    if row is None:
        raise DomainError(404, "该实物不在本箱")
    was_scanned = row.scanned
    session.delete(row)
    if was_scanned and item.status == "PACKED":
        item.status = "REGISTERED"
        item.version += 1
    session.flush()
    _event(session, "REMOVE", item.wallet_id, box_id=box.id, item_id=item.id,
           detail=f"从箱 {box_no} 移除 {item_no}{'（已撤回实扫）' if was_scanned else ''}")
    return {"box_no": box_no, "item_no": item_no, "removed": True,
            "was_scanned": was_scanned}


# ---------------------------------------------------------------- 封箱 / 拆封 / 发运
def _scanned_summary(session: Session, box: PackingBox) -> list[tuple[str, int, int, int, int]]:
    rows = (
        session.query(PackingPlacement, PackingItem)
        .join(PackingItem, PackingItem.id == PackingPlacement.packing_item_id)
        .filter(PackingPlacement.box_id == box.id, PackingPlacement.scanned.is_(True))
        .all()
    )
    return [(it.item_no, pl.x, pl.y, pl.w, pl.h) for pl, it in rows]


def seal_box(session: Session, *, box_no: str) -> dict:
    box = _lock_box(session, box_no)
    if box.status == "SEALED":
        raise DomainError(409, "该箱已封箱，不能重复封箱")
    if box.status == "SHIPPED":
        raise DomainError(409, "该箱已发运，不能封箱")
    placements = (
        session.query(PackingPlacement)
        .filter(PackingPlacement.box_id == box.id)
        .with_for_update()
        .all()
    )
    if not placements:
        raise DomainError(409, "空箱不可封箱")
    unscanned = [p for p in placements if not p.scanned]
    if unscanned:
        raise DomainError(409, f"存在 {len(unscanned)} 件未实扫的草稿（漏扫），封箱清单必须全部实扫")

    bw, bh = _box_dims()
    # 物理布局复核：全部实扫件不得越界/重叠
    geo_rows = []
    for p in placements:
        it = session.get(PackingItem, p.packing_item_id)
        geo_rows.append(geo.Placement(it.item_no, p.x, p.y, p.w, p.h))
    err = geo.validate_layout(geo_rows, bw, bh)
    if err:
        raise DomainError(409, f"封箱清单布局不合法：{err}")

    summary = _scanned_summary(session, box)
    box.manifest_hash = _manifest_hash(summary)
    box.status = "SEALED"
    box.sealed_at = utcnow()
    box.version += 1
    for p in placements:
        it = session.get(PackingItem, p.packing_item_id)
        if it.status == "PACKED":
            it.status = "SEALED"
            it.version += 1
    # 封后旧稿作废
    link = session.query(PackingBoxPlan).filter(PackingBoxPlan.box_id == box.id).one_or_none()
    if link is not None:
        plan = session.get(PackingPlan, link.plan_id)
        if plan is not None:
            plan.status = "STALE"
    session.flush()
    _event(session, "SEAL", box.wallet_id, box_id=box.id,
           detail=f"封箱 {box_no}，{len(placements)} 件，哈希 {box.manifest_hash[:12]}…")
    return {
        "box_no": box_no, "status": box.status, "manifest_hash": box.manifest_hash,
        "scanned_count": len(placements), "price": box.price,
    }


def unseal_box(session: Session, *, box_no: str) -> dict:
    box = _lock_box(session, box_no)
    if box.status == "SHIPPED":
        raise DomainError(409, "该箱已发运，不能拆封")
    if box.status != "SEALED":
        raise DomainError(409, "该箱未封箱，无需拆封")
    placements = (
        session.query(PackingPlacement)
        .filter(PackingPlacement.box_id == box.id)
        .with_for_update()
        .all()
    )
    box.status = "DRAFT"
    box.manifest_hash = None
    box.sealed_at = None
    box.version += 1
    for p in placements:
        it = session.get(PackingItem, p.packing_item_id)
        if it.status == "SEALED":
            it.status = "PACKED"
            it.version += 1
    session.flush()
    _event(session, "UNSEAL", box.wallet_id, box_id=box.id,
           detail=f"拆封 {box_no}，恢复为草稿以便换物后再检验")
    return {"box_no": box_no, "status": box.status}


def ship_box(session: Session, *, box_no: str) -> dict:
    box = _lock_box(session, box_no)
    if box.status == "SHIPPED":
        raise DomainError(409, "该箱已发运，拒绝重复发运")
    if box.status != "SEALED":
        raise DomainError(409, "只有已封箱且清单可交运的箱才能发运")
    placements = (
        session.query(PackingPlacement)
        .filter(PackingPlacement.box_id == box.id)
        .with_for_update()
        .all()
    )
    if not placements or any(not p.scanned for p in placements):
        raise DomainError(409, "存在未实扫的货物，封箱清单不可交运")
    summary = _scanned_summary(session, box)
    current_hash = _manifest_hash(summary)
    if box.manifest_hash != current_hash:
        raise DomainError(409, "封箱清单已被改动，与封箱哈希不一致，拒绝发运")

    if session.query(PackingShipment).filter(PackingShipment.box_id == box.id).one_or_none():
        raise DomainError(409, "该箱已存在发运记录，拒绝重复发运")

    shipment = PackingShipment(shipment_no=_ship_no(), box_id=box.id,
                               wallet_id=box.wallet_id, manifest_hash=current_hash)
    session.add(shipment)
    box.status = "SHIPPED"
    box.shipped_at = utcnow()
    box.version += 1
    for p in placements:
        it = session.get(PackingItem, p.packing_item_id)
        if it.status in ("SEALED", "PACKED"):
            it.status = "SHIPPED"
            it.version += 1
    session.flush()
    _event(session, "SHIP", box.wallet_id, box_id=box.id,
           detail=f"发运 {box_no}，发运号 {shipment.shipment_no}")
    return {"box_no": box_no, "shipment_no": shipment.shipment_no,
            "manifest_hash": current_hash, "status": box.status}


# ---------------------------------------------------------------- 演示初始化
def demo_setup(session: Session, *, buyer_username: str = "alice") -> dict:
    """构造题目示例：60×60、40×40、40×60 三件已成交实物，供打包台演示。

    走真实成交收口（FILLED 委托 + COMMITTED 台账 + 扣款），保持资金对账一致。
    """
    from .models import UserAuth  # 局部导入，避免顶层循环

    auth = session.query(UserAuth).filter(UserAuth.username == buyer_username).one_or_none()
    if auth is None:
        raise DomainError(404, f"买方账号 {buyer_username} 不存在")
    wallet = session.get(Wallet, auth.wallet_id)
    # 幂等：该买方已有在台实物则直接复用，避免重复扣款/重复造数
    existing = (
        session.query(PackingItem)
        .filter(PackingItem.wallet_id == wallet.id)
        .order_by(PackingItem.id)
        .all()
    )
    if existing:
        return {"wallet_id": wallet.id, "wallet_name": wallet.name,
                "items": [item_dict(session, it) for it in existing]}

    now = utcnow()
    specs = [("演示物-60x60", 60, 60), ("演示物-40x40", 40, 40), ("演示物-40x60", 40, 60)]
    registered = []
    for title, w, h in specs:
        price = 10
        auction = AuctionItem(
            title=title, description="打包台演示用已成交实物", start_price=price,
            increment=1, deadline=now, status="SETTLED", sale_price=price,
            settled_at=now,
        )
        session.add(auction)
        session.flush()
        seq = int(session.execute(text("SELECT nextval('accept_seq_seq')")).scalar_one())
        bid = Bid(item_id=auction.id, wallet_id=wallet.id, max_price=price,
                  accept_seq=seq, status="FILLED", frozen_amount=price,
                  idem_key=f"demo-{uuid.uuid4().hex[:16]}", filled_price=price,
                  filled_at=now)
        session.add(bid)
        session.flush()
        auction.winner_bid_id = bid.id
        wallet.balance -= price
        session.add(SettlementAttempt(item_id=auction.id, phase="COMMITTED",
                                      winner_bid_id=bid.id, sale_price=price,
                                      finished_at=now, note="demo"))
        session.flush()
        item_no = f"DEMO-{w}X{h}-{uuid.uuid4().hex[:6].upper()}"
        registered.append(register_item(
            session, auction_item_id=auction.id, item_no=item_no, width=w, height=h,
        ))
    return {"wallet_id": wallet.id, "wallet_name": wallet.name, "items": registered}
