"""认证与密码工具（本地虚构系统，演示级哈希即可，无外部身份源）。"""
from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import UserAuth

bearer = HTTPBearer(auto_error=False)


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$", 2)
    except ValueError:
        return False
    candidate = hash_password(password, salt).split("$", 2)[2]
    return hmac.compare_digest(candidate, digest)


def create_token(user: UserAuth) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "name": user.username,
        "wallet_id": user.wallet_id,
        "is_host": user.is_host,
        "iat": int(now.timestamp()),
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


class CurrentUser:
    def __init__(self, auth_id: int, wallet_id: int, is_host: bool):
        self.auth_id = auth_id
        self.wallet_id = wallet_id
        self.is_host = is_host


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> CurrentUser:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "缺少登录令牌")
    settings = get_settings()
    try:
        payload = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "令牌无效或已过期")
    auth = db.get(UserAuth, int(payload["sub"]))
    if auth is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户不存在")
    return CurrentUser(auth.id, auth.wallet_id, auth.is_host)


def require_host(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_host:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "仅主持人可操作")
    return user
