from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import UserAuth
from ..schemas import LoginIn, TokenOut
from ..security import create_token, get_current_user, verify_password, CurrentUser
from ..errors import DomainError

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=TokenOut)
def login(payload: LoginIn, db: Session = Depends(get_db)) -> TokenOut:
    user = db.query(UserAuth).filter(UserAuth.username == payload.username).one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise DomainError(401, "用户名或密码错误")
    return TokenOut(
        access_token=create_token(user),
        wallet_id=user.wallet_id,
        name=payload.username,
        is_host=user.is_host,
    )


@router.get("/me")
def me(user: CurrentUser = Depends(get_current_user)) -> dict:
    return {"auth_id": user.auth_id, "wallet_id": user.wallet_id, "is_host": user.is_host}
