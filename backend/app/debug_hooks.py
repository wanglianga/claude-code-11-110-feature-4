"""调试钩子：仅在 AUCTION_DEBUG=true 时生效，用于模拟「提交前停滞」与「结算中断」。

- 暂停点：线程事件，测试线程可在请求线程阻塞期间观察锁竞争，再放行。
- 崩溃点：落库开关（models.CrashPoint），触发一次后自动失效。
"""
from __future__ import annotations

import threading

# name -> Event（arm 后，请求线程在该点阻塞等待 set）
PAUSE_EVENTS: dict[str, threading.Event] = {}
# 已触发过的一次性崩溃点（独立于业务事务，业务回滚不影响一次性语义）
FIRED_POINTS: set[str] = set()
PAUSE_TIMEOUT_S = 30.0


def arm_pause(name: str) -> threading.Event:
    event = threading.Event()
    PAUSE_EVENTS[name] = event
    return event


def release_pause(name: str) -> None:
    event = PAUSE_EVENTS.pop(name, None)
    if event is not None:
        event.set()


def clear_pause(name: str) -> None:
    PAUSE_EVENTS.pop(name, None)


def wait_if_paused(name: str) -> None:
    event = PAUSE_EVENTS.get(name)
    if event is not None:
        event.wait(timeout=PAUSE_TIMEOUT_S)


def reset_fired() -> None:
    FIRED_POINTS.clear()


def fire_once(name: str) -> bool:
    """返回 True 表示本次应崩溃；同名点只生效一次，不受业务事务回滚影响。"""
    if name in FIRED_POINTS:
        return False
    FIRED_POINTS.add(name)
    return True
