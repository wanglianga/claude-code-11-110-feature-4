"""调试路由：仅 AUCTION_DEBUG=true 时挂载，用于验证停滞/崩溃恢复。"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import debug_hooks
from ..db import get_db
from ..models import CrashPoint
from ..security import CurrentUser, require_host

router = APIRouter(prefix="/api/debug", tags=["debug"])


@router.post("/crash/{name}")
def arm_crash(name: str, enabled: bool, _: CurrentUser = Depends(require_host),
              db: Session = Depends(get_db)) -> dict:
    row = db.get(CrashPoint, name)
    if row is None:
        row = CrashPoint(name=name, enabled=enabled, fired=False)
        db.add(row)
    else:
        row.enabled = enabled
        row.fired = False
    db.commit()
    return {"name": name, "enabled": enabled}


@router.post("/pause/{name}")
def arm_pause(name: str, _: CurrentUser = Depends(require_host)) -> dict:
    debug_hooks.arm_pause(name)
    return {"name": name, "state": "armed"}


@router.post("/pause/{name}/release")
def release_pause(name: str, _: CurrentUser = Depends(require_host)) -> dict:
    debug_hooks.release_pause(name)
    return {"name": name, "state": "released"}


@router.get("/crash-points")
def list_points(db: Session = Depends(get_db),
                _: CurrentUser = Depends(require_host)) -> list[dict]:
    return [{"name": r.name, "enabled": r.enabled, "fired": r.fired}
            for r in db.query(CrashPoint).all()]
