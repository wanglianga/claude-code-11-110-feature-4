"""定价纯函数：覆盖题目给出的全部口径示例。"""
from app.pricing import RankedBid, leading_price, rank_bids


def _b(id_, price, seq, wallet=None):
    return RankedBid(bid_id=id_, wallet_id=id_ if wallet is None else wallet,
                     max_price=price, accept_seq=seq)


def test_no_bid_no_price():
    assert leading_price(100, 10, []) is None


def test_single_bid_uses_start_price():
    # 仅一人时价为起价
    assert leading_price(100, 10, [_b(1, 180, 1)]) == 100


def test_two_bids_second_plus_increment_capped_by_top():
    # 起100、增10，甲180乙150 -> 甲领先价160
    bids = [_b(1, 180, 1, wallet=1), _b(2, 150, 2, wallet=2)]
    assert leading_price(100, 10, bids) == 160
    assert rank_bids(bids)[0].wallet_id == 1


def test_third_equal_limit_keeps_first_leader_and_price_180():
    # 丙晚报180：限价相同按序号升序，仍甲领先；价 min(180, 180)=180
    bids = [
        _b(1, 180, 1, wallet=1),
        _b(2, 150, 2, wallet=2),
        _b(3, 180, 3, wallet=3),
    ]
    ranked = rank_bids(bids)
    assert ranked[0].wallet_id == 1  # 同价序号小者领先
    assert leading_price(100, 10, bids) == 180


def test_price_capped_at_top_limit():
    # 次高+增幅超过最高限价时，取最高限价
    bids = [_b(1, 120, 1, wallet=1), _b(2, 118, 2, wallet=2)]
    assert leading_price(100, 10, bids) == 120


def test_rank_order_desc_price_asc_seq():
    bids = [_b(2, 150, 5), _b(3, 150, 2), _b(1, 200, 9)]
    ranked = rank_bids(bids)
    assert [b.bid_id for b in ranked] == [1, 3, 2]
