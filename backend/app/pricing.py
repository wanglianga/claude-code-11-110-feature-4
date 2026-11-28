"""纯函数定价规则（无 IO，便于单测）。

排序：限价降序、接受序号升序。
- 仅一人：领先价 = 起价
- 多人：领先价 = min(最高限价, 次高限价 + 固定增幅)
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class RankedBid:
    bid_id: int
    wallet_id: int
    max_price: int
    accept_seq: int


def rank_bids(bids: Sequence[RankedBid]) -> list[RankedBid]:
    return sorted(bids, key=lambda b: (-b.max_price, b.accept_seq))


def leading_price(start_price: int, increment: int, bids: Sequence[RankedBid]) -> int | None:
    ordered = rank_bids(bids)
    if not ordered:
        return None
    if len(ordered) == 1:
        return start_price
    top, second = ordered[0], ordered[1]
    return min(top.max_price, second.max_price + increment)


def leader(bids: Sequence[RankedBid]) -> RankedBid | None:
    ordered = rank_bids(bids)
    return ordered[0] if ordered else None
