from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import clock as clock_svc
from .. import services
from ..db import get_db
from ..schemas import ClockAdvanceIn, ClockOut, ClockPauseIn
from ..security import CurrentUser, require_host

router = APIRouter(prefix="/api/clock", tags=["clock"])


@router.get("", response_model=ClockOut)
def get_clock(db: Session = Depends(get_db)) -> ClockOut:
    now_v, paused, rate = clock_svc.snapshot(db)
    return ClockOut(now_virtual=now_v, paused=paused, rate=rate)


@router.post("/advance", response_model=ClockOut)
def advance(payload: ClockAdvanceIn, _: CurrentUser = Depends(require_host),
            db: Session = Depends(get_db)) -> ClockOut:
    def _work(session: Session):
        return clock_svc.advance(session, payload.seconds)

    now_v = services.run_transaction(db, _work)
    # 时钟越过截止点：先结算
    services.settle_due_items(db)
    snap = clock_svc.snapshot(db)
    return ClockOut(now_virtual=snap[0], paused=snap[1], rate=snap[2])


@router.post("/pause", response_model=ClockOut)
def pause(payload: ClockPauseIn, _: CurrentUser = Depends(require_host),
          db: Session = Depends(get_db)) -> ClockOut:
    def _work(session: Session):
        return clock_svc.set_paused(session, payload.paused)

    services.run_transaction(db, _work)
    snap = clock_svc.snapshot(db)
    return ClockOut(now_virtual=snap[0], paused=snap[1], rate=snap[2])
