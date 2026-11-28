"""平面单层装箱求解（纯函数，无 IO，便于单测）。

题目约束（全部按 1cm 整数坐标处理）：
- 仅矩形外廓；宽高已含保护包装，**不旋转**（w/h 固定）、**不堆叠**（单层）。
- 每件必须完整落在箱内：``0 <= x``、``x + w <= 箱宽``，y 同理；越界 1cm 即不可放。
- **可共边不可重叠**：相邻矩形接触边算合法，内部相交算非法。
- 箱内只装**同一买方**的货物（由服务层校验，本模块只管几何）。

两条可选路线（题目允许任一路线，无须全局最少）：
- ``shelf``：按清单顺序逐行货架，行宽不足另起一行且**不回填旧洞**。
- ``search``：在已放件的角点候选位置上做左下优先搜索，可重排顺序以压缩箱数。

无论哪条路线，输出都带**实际坐标、剩余空区、箱数、候选量**，
绝不按“总面积够了”就报装得下——面积只是必要条件，必须真正逐件摆放。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Sequence

# 题目给定的打包站参数（100×100 箱、每箱 10 积分、最多 2 箱、上限 20 积分）
DEFAULT_BOX_WIDTH = 100
DEFAULT_BOX_HEIGHT = 100
DEFAULT_PRICE_PER_BOX = 10
DEFAULT_MAX_BOXES = 2
DEFAULT_BUDGET = 20


@dataclass(frozen=True)
class PackItem:
    """待装货物：key 为唯一物品号，w/h 为含保护包装的外廓尺寸（厘米）。"""

    key: str
    w: int
    h: int


@dataclass(frozen=True)
class Placement:
    key: str
    x: int
    y: int
    w: int
    h: int

    def as_dict(self) -> dict:
        return {"key": self.key, "x": self.x, "y": self.y, "w": self.w, "h": self.h}


@dataclass
class BinLayout:
    index: int
    placements: list[Placement] = field(default_factory=list)
    free: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "placements": [p.as_dict() for p in self.placements],
            "free": self.free,
        }


@dataclass
class PackResult:
    strategy: str
    bins: list[BinLayout]
    box_count: int
    cost: int
    candidates: int
    feasible: bool
    reason: str | None
    order: list[str]

    def as_dict(self) -> dict:
        return {
            "strategy": self.strategy,
            "box_count": self.box_count,
            "cost": self.cost,
            "candidates": self.candidates,
            "feasible": self.feasible,
            "reason": self.reason,
            "order": self.order,
            "boxes": [b.as_dict() for b in self.bins],
        }


# ---------------------------------------------------------------- 几何基元
def overlaps(ax: int, ay: int, aw: int, ah: int,
             bx: int, by: int, bw: int, bh: int) -> bool:
    """严格相交；仅共边/共点不算重叠。"""
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def in_bounds(x: int, y: int, w: int, h: int, bw: int, bh: int) -> bool:
    return x >= 0 and y >= 0 and x + w <= bw and y + h <= bh


def free_rectangles(placements: Sequence[Placement], bw: int, bh: int) -> list[dict]:
    """用断头台切分维护剩余空区，返回互不重叠的矩形（已排序、去零）。"""
    free: list[tuple[int, int, int, int]] = [(0, 0, bw, bh)]
    for p in placements:
        nxt: list[tuple[int, int, int, int]] = []
        for fx, fy, fw, fh in free:
            # 与 p 不相交则原样保留
            if p.x >= fx + fw or p.x + p.w <= fx or p.y >= fy + fh or p.y + p.h <= fy:
                nxt.append((fx, fy, fw, fh))
                continue
            # 相交：沿 x/y 切成最多 4 块（left/right/below/above）
            if p.x > fx:
                nxt.append((fx, fy, p.x - fx, fh))
            if p.x + p.w < fx + fw:
                nxt.append((p.x + p.w, fy, fx + fw - (p.x + p.w), fh))
            ox0, ox1 = max(fx, p.x), min(fx + fw, p.x + p.w)
            if p.y > fy:
                nxt.append((ox0, fy, ox1 - ox0, p.y - fy))
            if p.y + p.h < fy + fh:
                nxt.append((ox0, p.y + p.h, ox1 - ox0, fy + fh - (p.y + p.h)))
        free = [r for r in nxt if r[2] > 0 and r[3] > 0]
    rects = [
        {"x": x, "y": y, "w": w, "h": h, "area": w * h}
        for (x, y, w, h) in free
    ]
    rects.sort(key=lambda r: (-r["area"], r["y"], r["x"]))
    return rects


def validate_layout(placements: Sequence[Placement], bw: int, bh: int) -> str | None:
    """校验一组摆放：越界或重叠返回错误说明，否则 None。"""
    for i, p in enumerate(placements):
        if not in_bounds(p.x, p.y, p.w, p.h, bw, bh):
            return f"物品 {p.key} 越界：{p.w}×{p.h} 放于 ({p.x},{p.y}) 超出 {bw}×{bh}"
        for q in placements[i + 1:]:
            if overlaps(p.x, p.y, p.w, p.h, q.x, q.y, q.w, q.h):
                return f"物品 {p.key} 与 {q.key} 重叠"
    return None


# ---------------------------------------------------------------- 路线一：逐行货架
def _solve_shelf(items: Sequence[PackItem], bw: int, bh: int) -> tuple[list[list[Placement]], int]:
    """按顺序逐行摆放；行宽不足另起行且不回填旧洞；行高超出另起一箱。"""
    bins: list[list[Placement]] = []
    current: list[Placement] = []
    x = y = row_h = 0
    candidates = 0
    for it in items:
        candidates += 1
        if x + it.w > bw:  # 行宽不足：另起一行（不回填旧洞）
            y += row_h
            x = 0
            row_h = 0
        if y + it.h > bh:  # 行高超出：另起一箱
            bins.append(current)
            current = []
            x = y = row_h = 0
        current.append(Placement(it.key, x, y, it.w, it.h))
        x += it.w
        row_h = max(row_h, it.h)
    if current:
        bins.append(current)
    return bins, candidates


# ---------------------------------------------------------------- 路线二：角点搜索
def _candidate_points(placed: Sequence[Placement], bw: int, bh: int) -> list[tuple[int, int]]:
    """左下优先的候选点：原点 + 每个已放件的右侧/上方角点。"""
    pts: set[tuple[int, int]] = {(0, 0)}
    for p in placed:
        if p.x + p.w < bw:
            pts.add((p.x + p.w, p.y))
        if p.y + p.h < bh:
            pts.add((p.x, p.y + p.h))
    return sorted(pts, key=lambda t: (t[1], t[0]))


def _fits(placed: Sequence[Placement], it: PackItem, x: int, y: int,
          bw: int, bh: int) -> bool:
    if not in_bounds(x, y, it.w, it.h, bw, bh):
        return False
    return not any(overlaps(x, y, it.w, it.h, p.x, p.y, p.w, p.h) for p in placed)


def _solve_search(order: Sequence[PackItem], bw: int, bh: int) -> tuple[list[list[Placement]], int]:
    bins: list[list[Placement]] = []
    candidates = 0
    for it in order:
        placed_ok = False
        for b in bins:
            for cx, cy in _candidate_points(b, bw, bh):
                candidates += 1
                if _fits(b, it, cx, cy, bw, bh):
                    b.append(Placement(it.key, cx, cy, it.w, it.h))
                    placed_ok = True
                    break
            if placed_ok:
                break
        if not placed_ok:
            bins.append([Placement(it.key, 0, 0, it.w, it.h)])
            candidates += 1
    return bins, candidates


def _orderings(items: Sequence[PackItem]) -> list[tuple[str, list[PackItem]]]:
    idx = {it.key: i for i, it in enumerate(items)}
    return [
        ("input", list(items)),
        ("height_desc", sorted(items, key=lambda i: (-i.h, -i.w, idx[i.key]))),
        ("width_desc", sorted(items, key=lambda i: (-i.w, -i.h, idx[i.key]))),
        ("area_desc", sorted(items, key=lambda i: (-(i.w * i.h), -max(i.w, i.h), idx[i.key]))),
    ]


def _finalize(strategy: str, raw_bins: list[list[Placement]], candidates: int,
              order: list[str], bw: int, bh: int, price: int,
              max_boxes: int, budget: int) -> PackResult:
    bins = [
        BinLayout(index=i, placements=placements,
                  free=free_rectangles(placements, bw, bh))
        for i, placements in enumerate(raw_bins)
    ]
    box_count = len(bins)
    cost = box_count * price
    feasible = box_count <= max_boxes and cost <= budget
    reason = None
    if not feasible:
        reason = (
            f"需要 {box_count} 个箱、费用 {cost} 积分，"
            f"超过上限（最多 {max_boxes} 箱 / {budget} 积分）"
        )
    return PackResult(strategy=strategy, bins=bins, box_count=box_count, cost=cost,
                      candidates=candidates, feasible=feasible, reason=reason, order=order)


def solve(items: Sequence[PackItem], *, bw: int = DEFAULT_BOX_WIDTH,
          bh: int = DEFAULT_BOX_HEIGHT, price: int = DEFAULT_PRICE_PER_BOX,
          max_boxes: int = DEFAULT_MAX_BOXES, budget: int = DEFAULT_BUDGET,
          strategy: str = "auto") -> PackResult:
    """求解布局。strategy ∈ {shelf, search, auto}。

    - 任一件宽或高超过箱体（不可旋转）则直接不可行。
    - auto 同时尝试两条路线，取箱数更少者（并列时优先 shelf，保证确定性）。
    """
    items = list(items)
    if not items:
        return PackResult(strategy=strategy, bins=[], box_count=0, cost=0,
                          candidates=0, feasible=True, reason=None, order=[])

    oversized = [i for i in items if i.w > bw or i.h > bh]
    if oversized:
        k = oversized[0]
        return PackResult(
            strategy=strategy, bins=[], box_count=0, cost=0, candidates=0,
            feasible=False,
            reason=f"物品 {k.key} 尺寸 {k.w}×{k.h} 超过箱体 {bw}×{bh}（不可旋转）",
            order=[i.key for i in items],
        )

    if strategy == "shelf":
        raw, cand = _solve_shelf(items, bw, bh)
        return _finalize("shelf", raw, cand, [i.key for i in items], bw, bh,
                         price, max_boxes, budget)

    if strategy == "search":
        best: tuple[int, int, list[PackItem], list[list[Placement]]] | None = None
        for _name, order in _orderings(items):
            raw, cand = _solve_search(order, bw, bh)
            score = (len(raw), cand)
            if best is None or score < (best[0], best[1]):
                best = (len(raw), cand, order, raw)
        assert best is not None
        return _finalize("search", best[3], best[1], [i.key for i in best[2]],
                         bw, bh, price, max_boxes, budget)

    # auto：两条路线都跑，取箱数更少者；并列优先 shelf（确定性）
    shelf_raw, shelf_cand = _solve_shelf(items, bw, bh)
    shelf_res = _finalize("shelf", shelf_raw, shelf_cand, [i.key for i in items],
                          bw, bh, price, max_boxes, budget)

    best_search: tuple[int, int, list[PackItem], list[list[Placement]]] | None = None
    for _name, order in _orderings(items):
        raw, cand = _solve_search(order, bw, bh)
        if best_search is None or (len(raw), cand) < (best_search[0], best_search[1]):
            best_search = (len(raw), cand, order, raw)
    assert best_search is not None
    search_res = _finalize("search", best_search[3], best_search[1],
                           [i.key for i in best_search[2]], bw, bh, price,
                           max_boxes, budget)

    if search_res.box_count < shelf_res.box_count:
        search_res.strategy = "auto->search"
        return search_res
    # 并列或货架更优时选 shelf，保证确定性
    shelf_res.strategy = "auto->shelf"
    return shelf_res


def placements_from_rows(rows: Iterable[dict]) -> list[Placement]:
    """把 {key,x,y,w,h} 行转成 Placement 列表（供服务层校验/空区计算复用）。"""
    return [Placement(r["key"], int(r["x"]), int(r["y"]), int(r["w"]), int(r["h"]))
            for r in rows]
