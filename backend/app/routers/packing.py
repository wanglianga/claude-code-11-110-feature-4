"""打包交付站 API。

写操作统一走 `run_idempotent`（客户端 `idem_key` 去重）与 `run_transaction`
（锁超时/冲突重试），与竞拍模块复用同一套并发基础设施。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import packing_service as svc
from ..db import get_db
from ..schemas import (
    BoxOut,
    PackingApplyIn,
    PackingDimensionIn,
    PackingEventOut,
    PackingItemOut,
    PackingPlanIn,
    PackingPlanOut,
    PackingRegisterIn,
    PackingRemoveIn,
    PackingScanIn,
    PackingSealIn,
    PackingSettledTradeOut,
    PackingShipIn,
)
from ..security import CurrentUser, get_current_user, require_host
from ..services import run_idempotent, run_transaction

router = APIRouter(prefix="/api/packing", tags=["packing"])


# ---------------------------------------------------------------- 查询
@router.get("/settled-trades", response_model=list[PackingSettledTradeOut])
def settled_trades(_: CurrentUser = Depends(get_current_user),
                   db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_settled_trades(db)


@router.get("/wallets")
def wallets(_: CurrentUser = Depends(get_current_user),
            db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_wallets(db)


@router.get("/items", response_model=list[PackingItemOut])
def items(wallet_id: int | None = None, _: CurrentUser = Depends(get_current_user),
          db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_items(db, wallet_id)


@router.get("/boxes", response_model=list[BoxOut])
def boxes(wallet_id: int | None = None, _: CurrentUser = Depends(get_current_user),
          db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_boxes(db, wallet_id)


@router.get("/plans", response_model=list[PackingPlanOut])
def plans(wallet_id: int | None = None, _: CurrentUser = Depends(get_current_user),
          db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_plans(db, wallet_id)


@router.get("/events", response_model=list[PackingEventOut])
def events(wallet_id: int | None = None, _: CurrentUser = Depends(get_current_user),
           db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_events(db, wallet_id)


# ---------------------------------------------------------------- 登记 / 更正
@router.post("/items", response_model=PackingItemOut, status_code=201)
def register_item(payload: PackingRegisterIn, _: CurrentUser = Depends(require_host),
                  db: Session = Depends(get_db)) -> dict:
    data = payload.model_dump()

    def _work(session: Session):
        body = svc.register_item(
            session, auction_item_id=payload.auction_item_id, item_no=payload.item_no,
            width=payload.width, height=payload.height,
        )
        return 201, body

    _status, body, _replayed = run_idempotent(db, "PACK_REGISTER", payload.idem_key, data, _work)
    return body


@router.patch("/items/{item_id}", response_model=PackingItemOut)
def correct_dimension(item_id: int, payload: PackingDimensionIn,
                      _: CurrentUser = Depends(require_host),
                      db: Session = Depends(get_db)) -> dict:
    data = payload.model_dump()

    def _work(session: Session):
        body = svc.correct_dimension(
            session, item_id=item_id, width=payload.width, height=payload.height,
            expected_version=payload.expected_version,
        )
        return 200, body

    _status, body, _replayed = run_idempotent(
        db, "PACK_CORRECT", payload.idem_key, {**data, "item_id": item_id}, _work
    )
    return body


# ---------------------------------------------------------------- 布局
@router.post("/plans", response_model=PackingPlanOut, status_code=201)
def create_plan(payload: PackingPlanIn, _: CurrentUser = Depends(get_current_user),
                db: Session = Depends(get_db)) -> dict:
    def _work(session: Session):
        return 201, svc.create_plan(session, wallet_id=payload.wallet_id,
                                    strategy=payload.strategy)

    _status, body = run_transaction(db, _work)
    return body


@router.post("/plans/{plan_id}/apply")
def apply_plan(plan_id: int, payload: PackingApplyIn,
               _: CurrentUser = Depends(get_current_user),
               db: Session = Depends(get_db)) -> dict:
    def _work(session: Session):
        return 200, svc.apply_plan(session, plan_id=plan_id)

    _status, body, _replayed = run_idempotent(
        db, "PACK_APPLY", payload.idem_key, {"plan_id": plan_id}, _work
    )
    return body


# ---------------------------------------------------------------- 入箱 / 封箱 / 发运
@router.post("/scan")
def scan(payload: PackingScanIn, _: CurrentUser = Depends(get_current_user),
         db: Session = Depends(get_db)) -> dict:
    data = payload.model_dump()

    def _work(session: Session):
        body = svc.scan_into_box(
            session, box_no=payload.box_no, item_no=payload.item_no,
            x=payload.x, y=payload.y,
        )
        return 200, body

    _status, body, _replayed = run_idempotent(db, "PACK_SCAN", payload.idem_key, data, _work)
    return body


@router.post("/remove")
def remove(payload: PackingRemoveIn, _: CurrentUser = Depends(get_current_user),
           db: Session = Depends(get_db)) -> dict:
    data = payload.model_dump()

    def _work(session: Session):
        body = svc.remove_from_box(session, box_no=payload.box_no,
                                   item_no=payload.item_no)
        return 200, body

    _status, body, _replayed = run_idempotent(db, "PACK_REMOVE", payload.idem_key, data, _work)
    return body


@router.post("/boxes/{box_no}/seal")
def seal(box_no: str, payload: PackingSealIn,
         _: CurrentUser = Depends(get_current_user),
         db: Session = Depends(get_db)) -> dict:
    def _work(session: Session):
        return 200, svc.seal_box(session, box_no=box_no)

    _status, body, _replayed = run_idempotent(
        db, "PACK_SEAL", payload.idem_key, {"box_no": box_no}, _work
    )
    return body


@router.post("/boxes/{box_no}/unseal")
def unseal(box_no: str, _: CurrentUser = Depends(get_current_user),
           db: Session = Depends(get_db)) -> dict:
    def _work(session: Session):
        return 200, svc.unseal_box(session, box_no=box_no)

    return run_transaction(db, _work)[1]


@router.post("/boxes/{box_no}/ship")
def ship(box_no: str, payload: PackingShipIn,
         _: CurrentUser = Depends(get_current_user),
         db: Session = Depends(get_db)) -> dict:
    def _work(session: Session):
        return 200, svc.ship_box(session, box_no=box_no)

    _status, body, _replayed = run_idempotent(
        db, "PACK_SHIP", payload.idem_key, {"box_no": box_no}, _work
    )
    return body


# ---------------------------------------------------------------- 演示
@router.post("/demo", status_code=201)
def demo(_: CurrentUser = Depends(require_host), db: Session = Depends(get_db)) -> dict:
    def _work(session: Session):
        return 200, svc.demo_setup(session)

    _status, body = run_transaction(db, _work)
    return body
