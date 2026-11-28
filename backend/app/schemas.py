"""请求/响应协议。行情投影刻意不含他人限价字段。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


# ---------------- 认证 ----------------
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    wallet_id: int
    name: str
    is_host: bool


# ---------------- 时钟 ----------------
class ClockOut(BaseModel):
    now_virtual: datetime
    paused: bool
    rate: float


class ClockAdvanceIn(BaseModel):
    seconds: int = Field(gt=0, le=60 * 60 * 24)


class ClockPauseIn(BaseModel):
    paused: bool


# ---------------- 拍品（主持台） ----------------
class ItemCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=512)
    start_price: int = Field(gt=0)
    increment: int = Field(gt=0)
    # 相对当前虚拟时间的秒数
    duration_seconds: int = Field(gt=0, le=60 * 60 * 24 * 7)
    idem_key: str = Field(min_length=8, max_length=64)


class ItemUpdateIn(BaseModel):
    title: str | None = Field(default=None, max_length=128)
    description: str | None = Field(default=None, max_length=512)
    start_price: int | None = Field(default=None, gt=0)
    increment: int | None = Field(default=None, gt=0)
    deadline: datetime | None = None
    version: int  # 乐观锁：旧页提交会被拒绝


class BidView(BaseModel):
    """行情中的委托视图：绝不携带 max_price（本人除外，见 service 投影）。"""

    bid_id: int
    wallet_id: int
    wallet_name: str
    accept_seq: int
    status: str
    is_mine: bool
    max_price: int | None = None  # 仅本人可见


class ItemOut(BaseModel):
    id: int
    title: str
    description: str
    start_price: int
    increment: int
    deadline: datetime
    status: str
    version: int
    leading_price: int | None
    leader_wallet_id: int | None
    leader_name: str | None
    active_bid_count: int
    winner_wallet_id: int | None = None
    winner_name: str | None = None
    sale_price: int | None = None
    settled_at: datetime | None = None
    bids: list[BidView] = Field(default_factory=list)


# ---------------- 委托 ----------------
class BidPlaceIn(BaseModel):
    item_id: int
    max_price: int = Field(gt=0)
    idem_key: str = Field(min_length=8, max_length=64)
    # 旧页防护：提交时携带的拍品版本，过期则拒绝（None 表示不校验）
    expected_item_version: int | None = None


class BidRaiseIn(BaseModel):
    bid_id: int
    new_max_price: int = Field(gt=0)
    idem_key: str = Field(min_length=8, max_length=64)
    expected_bid_version: int  # 旧页防护


class BidWithdrawIn(BaseModel):
    bid_id: int
    idem_key: str = Field(min_length=8, max_length=64)
    expected_bid_version: int


class BidOut(BaseModel):
    id: int
    item_id: int
    wallet_id: int
    max_price: int
    accept_seq: int
    status: str
    frozen_amount: int
    version: int
    filled_price: int | None = None
    filled_at: datetime | None = None


# ---------------- 钱包 ----------------
class WalletOut(BaseModel):
    id: int
    name: str
    balance: int
    frozen_total: int
    available: int
    is_host: bool


class FrozenRow(BaseModel):
    item_id: int
    item_title: str
    bid_id: int
    frozen_amount: int
    accept_seq: int
    status: str


# ---------------- 成交单 ----------------
class TradeOut(BaseModel):
    item_id: int
    item_title: str
    bid_id: int
    wallet_id: int
    wallet_name: str
    sale_price: int
    filled_at: datetime
    settlement_attempt_id: int


# ================================================================ 打包交付站
class PackingRegisterIn(BaseModel):
    """由一条已成交交易登记实物：唯一物品号 + 含保护包装的外廓尺寸。"""

    auction_item_id: int
    item_no: str = Field(min_length=1, max_length=64)
    width: int = Field(gt=0, le=10_000)
    height: int = Field(gt=0, le=10_000)
    idem_key: str = Field(min_length=8, max_length=64)


class PackingDimensionIn(BaseModel):
    width: int = Field(gt=0, le=10_000)
    height: int = Field(gt=0, le=10_000)
    expected_version: int
    idem_key: str = Field(min_length=8, max_length=64)


class PackingItemOut(BaseModel):
    id: int
    item_no: str
    auction_item_id: int
    auction_title: str | None = None
    sale_price: int | None = None
    wallet_id: int
    wallet_name: str
    width: int
    height: int
    status: str
    version: int
    prev_width: int | None = None
    prev_height: int | None = None
    box_no: str | None = None  # 若已实扫入箱，显示所在箱号


class FreeRectOut(BaseModel):
    x: int
    y: int
    w: int
    h: int
    area: int


class PlacementOut(BaseModel):
    item_no: str
    x: int
    y: int
    w: int
    h: int
    scanned: bool
    scanned_at: datetime | None = None


class BoxOut(BaseModel):
    id: int
    box_no: str
    wallet_id: int
    wallet_name: str
    status: str
    price: int
    box_width: int
    box_height: int
    version: int
    manifest_hash: str | None = None
    sealed_at: datetime | None = None
    shipped_at: datetime | None = None
    placements: list[PlacementOut] = Field(default_factory=list)
    free: list[FreeRectOut] = Field(default_factory=list)
    scanned_count: int
    total_count: int


class PlanPlacementOut(BaseModel):
    key: str
    x: int
    y: int
    w: int
    h: int


class PlanBoxOut(BaseModel):
    index: int
    placements: list[PlanPlacementOut]
    free: list[FreeRectOut]


class PackingPlanIn(BaseModel):
    wallet_id: int
    strategy: str = Field(default="auto", pattern="^(auto|shelf|search)$")


class PackingPlanOut(BaseModel):
    id: int
    wallet_id: int
    wallet_name: str
    strategy: str
    box_count: int
    cost: int
    candidates: int
    feasible: bool
    reason: str | None = None
    status: str
    order: list[str] = Field(default_factory=list)
    boxes: list[PlanBoxOut] = Field(default_factory=list)
    created_at: datetime


class PackingScanIn(BaseModel):
    box_no: str
    item_no: str
    # 省略坐标时采用当前草稿位置；交付员可覆盖为实扫位置
    x: int | None = Field(default=None, ge=0)
    y: int | None = Field(default=None, ge=0)
    idem_key: str = Field(min_length=8, max_length=64)


class PackingRemoveIn(BaseModel):
    box_no: str
    item_no: str
    idem_key: str = Field(min_length=8, max_length=64)


class PackingApplyIn(BaseModel):
    idem_key: str = Field(min_length=8, max_length=64)


class PackingSealIn(BaseModel):
    idem_key: str = Field(min_length=8, max_length=64)


class PackingShipIn(BaseModel):
    idem_key: str = Field(min_length=8, max_length=64)


class PackingEventOut(BaseModel):
    id: int
    kind: str
    wallet_id: int
    box_id: int | None = None
    packing_item_id: int | None = None
    detail: str
    created_at: datetime


class PackingSettledTradeOut(BaseModel):
    item_id: int
    item_title: str
    wallet_id: int
    wallet_name: str
    sale_price: int
    filled_at: datetime
    registered: bool
