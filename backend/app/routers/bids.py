from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import services
from ..db import get_db
from ..schemas import BidOut, BidPlaceIn, BidRaiseIn, BidWithdrawIn
from ..security import CurrentUser, get_current_user

router = APIRouter(prefix="/api/bids", tags=["bids"])


@router.post("", response_model=BidOut, status_code=201)
def place_bid(payload: BidPlaceIn, user: CurrentUser = Depends(get_current_user),
              db: Session = Depends(get_db)) -> dict:
    data = payload.model_dump()

    def _work(session: Session):
        body = services.place_bid(
            session,
            wallet_id=user.wallet_id,
            item_id=payload.item_id,
            max_price=payload.max_price,
            expected_item_version=payload.expected_item_version,
            idem_key=payload.idem_key,
        )
        return 201, body

    status_code, body, _replayed = services.run_idempotent(
        db, "BID", payload.idem_key, data, _work
    )
    return body


@router.post("/raise", response_model=BidOut)
def raise_bid(payload: BidRaiseIn, user: CurrentUser = Depends(get_current_user),
              db: Session = Depends(get_db)) -> dict:
    data = payload.model_dump()

    def _work(session: Session):
        body = services.raise_bid(
            session,
            wallet_id=user.wallet_id,
            bid_id=payload.bid_id,
            new_max_price=payload.new_max_price,
            expected_bid_version=payload.expected_bid_version,
        )
        return 200, body

    _status, body, _replayed = services.run_idempotent(
        db, "BID_RAISE", payload.idem_key, data, _work
    )
    return body


@router.post("/withdraw", response_model=BidOut)
def withdraw_bid(payload: BidWithdrawIn, user: CurrentUser = Depends(get_current_user),
                 db: Session = Depends(get_db)) -> dict:
    data = payload.model_dump()

    def _work(session: Session):
        body = services.withdraw_bid(
            session,
            wallet_id=user.wallet_id,
            bid_id=payload.bid_id,
            expected_bid_version=payload.expected_bid_version,
        )
        return 200, body

    _status, body, _replayed = services.run_idempotent(
        db, "BID_WITHDRAW", payload.idem_key, data, _work
    )
    return body


@router.get("/mine", response_model=list[BidOut])
def my_bids(user: CurrentUser = Depends(get_current_user),
            db: Session = Depends(get_db)) -> list[dict]:
    from ..models import Bid

    rows = db.query(Bid).filter(Bid.wallet_id == user.wallet_id).order_by(Bid.id).all()
    return [services._bid_dict(b) for b in rows]
