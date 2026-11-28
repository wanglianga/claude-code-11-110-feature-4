from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import services
from ..db import get_db
from ..schemas import FrozenRow, TradeOut, WalletOut
from ..security import CurrentUser, get_current_user, require_host

router = APIRouter(prefix="/api/wallet", tags=["wallet"])


@router.get("", response_model=WalletOut)
def my_wallet(user: CurrentUser = Depends(get_current_user),
              db: Session = Depends(get_db)) -> dict:
    return services.wallet_view(db, user.wallet_id)


@router.get("/frozen", response_model=list[FrozenRow])
def my_frozen(user: CurrentUser = Depends(get_current_user),
              db: Session = Depends(get_db)) -> list[dict]:
    return services.frozen_rows(db, user.wallet_id)


@router.get("/trades", response_model=list[TradeOut])
def my_trades(user: CurrentUser = Depends(get_current_user),
              db: Session = Depends(get_db)) -> list[dict]:
    return services.trade_rows(db, user.wallet_id)


@router.get("/all-trades", response_model=list[TradeOut])
def all_trades(_: CurrentUser = Depends(require_host),
               db: Session = Depends(get_db)) -> list[dict]:
    """主持台成交单（全场，同品只一成交号）。"""
    return services.list_trades_all(db)
