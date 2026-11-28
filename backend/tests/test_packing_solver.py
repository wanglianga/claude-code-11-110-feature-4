"""打包求解纯函数：题目示例两条路线、越界/共边/重叠、面积反例。"""
from app import packing as geo


def _items(*specs):
    return [geo.PackItem(k, w, h) for k, w, h in specs]


def test_textbook_shelf_route_two_boxes():
    """60×60、40×40、40×60：逐行货架 -> 首行 A+B，第三件另起行超高，只能 2 箱。"""
    items = _items(("A", 60, 60), ("B", 40, 40), ("C", 40, 60))
    r = geo.solve(items, strategy="shelf")
    assert r.box_count == 2
    assert r.feasible and r.cost == 20
    first, second = r.bins
    # 首行前两件高 60（A 高 60，行高 60）；B 放 (60,0)
    placed = {p.key: (p.x, p.y, p.w, p.h) for p in first.placements}
    assert placed["A"] == (0, 0, 60, 60)
    assert placed["B"] == (60, 0, 40, 40)
    # 第三件 40×60 行宽够但行高 60+60 超出 -> 另起一箱
    assert [p.key for p in second.placements] == ["C"]


def test_textbook_search_route_one_box():
    """换搜索路线：A(0,0)、C(60,0)、B(0,60)，仅 1 箱 10 积分。"""
    items = _items(("A", 60, 60), ("B", 40, 40), ("C", 40, 60))
    r = geo.solve(items, strategy="search")
    assert r.box_count == 1 and r.cost == 10 and r.feasible
    placed = {p.key: (p.x, p.y, p.w, p.h) for p in r.bins[0].placements}
    # 搜索路线允许重排；至少三件无重叠且落在箱内
    geo_list = [geo.Placement(k, *v) for k, v in placed.items()]
    assert geo.validate_layout(geo_list, 100, 100) is None
    # 题目给的另一条可行解：A(0,0)、C(60,0)、B(0,60)
    manual = [
        geo.Placement("A", 0, 0, 60, 60),
        geo.Placement("C", 60, 0, 40, 60),
        geo.Placement("B", 0, 60, 40, 40),
    ]
    assert geo.validate_layout(manual, 100, 100) is None


def test_auto_prefers_fewer_boxes():
    items = _items(("A", 60, 60), ("B", 40, 40), ("C", 40, 60))
    r = geo.solve(items)  # auto
    assert r.box_count == 1
    assert r.strategy.startswith("auto")


def test_one_centimeter_overflow_rejected():
    assert geo.in_bounds(0, 0, 101, 100, 100, 100) is False
    assert geo.in_bounds(0, 0, 100, 100, 100, 100) is True
    # 越界 1cm 的布局校验失败
    bad = [geo.Placement("A", 0, 0, 100, 100), geo.Placement("B", 1, 0, 100, 100)]
    assert geo.validate_layout(bad, 100, 100) is not None


def test_shared_edge_allowed_overlap_rejected():
    # 共边不算重叠
    assert geo.overlaps(0, 0, 60, 60, 60, 0, 40, 60) is False
    # 内部相交算重叠
    assert geo.overlaps(0, 0, 60, 60, 50, 50, 30, 30) is True


def test_area_not_sufficient_three_60s_need_three_boxes():
    """三件 60×60 面积 10800 < 2×10000，但平面单层放不下 -> 必须 3 箱、超上限。"""
    items = _items(("A", 60, 60), ("B", 60, 60), ("C", 60, 60))
    r = geo.solve(items)
    assert r.box_count == 3
    assert not r.feasible  # 3 箱/30 积分超上限（2 箱/20 积分）
    assert "3" in (r.reason or "")


def test_oversized_item_infeasible():
    r = geo.solve(_items(("X", 120, 30)))
    assert r.box_count == 0 and not r.feasible
    assert "超过箱体" in (r.reason or "")


def test_free_rectangles_are_disjoint_and_within_box():
    placements = [
        geo.Placement("A", 0, 0, 60, 60),
        geo.Placement("B", 60, 0, 40, 40),
        geo.Placement("C", 0, 60, 40, 40),
    ]
    rects = geo.free_rectangles(placements, 100, 100)
    # 每个空区落箱内、互不重叠
    for f in rects:
        assert geo.in_bounds(f["x"], f["y"], f["w"], f["h"], 100, 100)
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            a, b = rects[i], rects[j]
            assert not geo.overlaps(a["x"], a["y"], a["w"], a["h"],
                                    b["x"], b["y"], b["w"], b["h"])


def test_candidates_reported():
    items = _items(("A", 60, 60), ("B", 40, 40), ("C", 40, 60))
    r = geo.solve(items, strategy="search")
    assert r.candidates >= 3  # 至少每件尝试过一次候选点
