"""服务端模拟时钟。

- 单例行存于 clock_state；虚拟时间 = now_virtual(基准) + (真实时间 - anchor_real) * rate，
  暂停期间不推进。
- 主持人可快进（advance），到截止的拍品由结算器先结算、再由委托接口拒绝新报。
- 时钟只进不退，任何写操作都在事务内对该行 SELECT ... FOR UPDATE。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .models import ClockState

EPOCH = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _row(db: Session, for_update: bool = False) -> ClockState:
    q = db.query(ClockState)
    if for_update:
        q = q.with_for_update()
    row = q.filter(ClockState.id == 1).one_or_none()
    if row is None:
        row = ClockState(
            id=1,
            now_virtual=EPOCH,
            paused=False,
            rate=1.0,
            anchor_real=datetime.now(timezone.utc),
        )
        db.add(row)
        db.flush()
    return row


def init_clock(db: Session) -> ClockState:
    return _row(db, for_update=True)


def now(db: Session, for_update: bool = False) -> datetime:
    """当前虚拟时间。"""
    row = _row(db, for_update)
    if row.paused:
        return _aware(row.now_virtual)
    real_now = datetime.now(timezone.utc)
    elapsed = (_aware(real_now) - _aware(row.anchor_real)).total_seconds() * row.rate
    return _aware(row.now_virtual) + timedelta(seconds=elapsed)


def advance(db: Session, seconds: int) -> datetime:
    """主持人快进虚拟时钟（只进不退）。"""
    row = _row(db, for_update=True)
    current = now(db)  # 先按现有参数算出当前虚拟时刻
    row.now_virtual = current + timedelta(seconds=seconds)
    row.anchor_real = datetime.now(timezone.utc)
    db.flush()
    return _aware(row.now_virtual)


def set_paused(db: Session, paused: bool) -> datetime:
    row = _row(db, for_update=True)
    if row.paused == paused:
        return _aware(row.now_virtual if paused else now(db))
    if paused:
        # 暂停：固化当前虚拟时刻
        row.now_virtual = now(db)
        row.paused = True
        row.anchor_real = datetime.now(timezone.utc)
    else:
        # 恢复：从固化时刻继续
        row.paused = False
        row.anchor_real = datetime.now(timezone.utc)
    db.flush()
    return now(db)


def snapshot(db: Session) -> tuple[datetime, bool, float]:
    row = _row(db)
    return now(db), row.paused, row.rate
