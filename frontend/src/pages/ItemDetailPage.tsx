import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import type { BidInfo, ItemInfo } from "../types";

const BID_STATUS: Record<string, string> = {
  ACTIVE: "有效",
  WITHDRAWN: "已撤回",
  OUTBID: "已被超越",
  FILLED: "成交",
  LOST: "落选",
};

export default function ItemDetailPage() {
  const { id } = useParams<{ id: string }>();
  const itemId = Number(id);
  const { user } = useAuth();
  const [item, setItem] = useState<ItemInfo | null>(null);
  const [myBids, setMyBids] = useState<BidInfo[]>([]);
  const [price, setPrice] = useState("");
  const [raisePrice, setRaisePrice] = useState("");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(() => {
    api.item(itemId).then(setItem).catch(() => undefined);
    api.myBids().then(setMyBids).catch(() => undefined);
  }, [itemId]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 2500);
    return () => clearInterval(timer);
  }, [load]);

  if (!item) return <div>加载中…</div>;

  const myActiveView = item.bids.find((b) => b.is_mine && b.status === "ACTIVE");
  // 乐观锁版本号来自本人委托接口；旧页用过期版本提交会被服务端拒绝
  const myActiveBid = myBids.find((b) => b.id === myActiveView?.bid_id && b.status === "ACTIVE");
  const closed = item.status !== "OPEN";

  const guard = (fn: () => Promise<void>) => async () => {
    setMessage(null);
    try {
      await fn();
      load();
    } catch (err) {
      setMessage({ ok: false, text: err instanceof ApiError ? err.message : "操作失败" });
    }
  };

  const place = guard(async () => {
    await api.placeBid(itemId, Number(price), item!.version);
    setPrice("");
    setMessage({ ok: true, text: "委托已受理并冻结全部限价" });
  });

  const raise = guard(async () => {
    if (!myActiveBid) return;
    await api.raiseBid(myActiveBid.id, Number(raisePrice), myActiveBid.version);
    setRaisePrice("");
    setMessage({ ok: true, text: "提价成功，接受序号保持不变" });
  });

  const withdraw = guard(async () => {
    if (!myActiveBid) return;
    await api.withdrawBid(myActiveBid.id, myActiveBid.version);
    setMessage({ ok: true, text: "已撤回，冻结积分立即释放" });
  });

  return (
    <div className="detail-layout">
      <section className="card">
        <div className="item-title-row">
          <h2>{item.title}</h2>
          <span className={`badge badge-${item.status.toLowerCase()}`}>
            {item.status === "OPEN" ? "竞拍中" : item.status === "SETTLED" ? "已成交" : item.status === "UNSOLD" ? "流拍" : "结算中"}
          </span>
        </div>
        <p className="muted">{item.description}</p>
        <dl className="kv">
          <div><dt>起价 / 固定增幅</dt><dd>{item.start_price} / {item.increment}</dd></div>
          <div><dt>截止（虚拟时间）</dt><dd>{new Date(item.deadline).toLocaleString("zh-CN", { hour12: false })}</dd></div>
          <div><dt>领先价（一人为起价；多人为 min(最高限价, 次高限价+增幅)）</dt><dd><strong className="lead-price">{item.leading_price ?? "—"}</strong></dd></div>
          <div><dt>领先人</dt><dd>{item.leader_name ?? "—"}</dd></div>
          {item.sale_price != null && <div><dt>成交价 / 得主</dt><dd>{item.sale_price} · {item.winner_name}</dd></div>}
        </dl>

        {message && <div className={message.ok ? "notice" : "error"}>{message.text}</div>}

        {!closed && !myActiveBid && (
          <form className="action-row" onSubmit={(e) => { e.preventDefault(); void place(); }}>
            <label>提交最高委托（限价）
              <input type="number" min={item.start_price} value={price}
                     onChange={(e) => setPrice(e.target.value)} required />
            </label>
            <button className="btn btn-primary" disabled={!price}>提交委托</button>
            <span className="hint">低于起价 {item.start_price} 将被拒绝；受理即冻结全部限价</span>
          </form>
        )}

        {!closed && myActiveBid && (
          <div className="action-row">
            <form className="inline-form" onSubmit={(e) => { e.preventDefault(); void raise(); }}>
              <label>提价（保留原接受序号，当前限价 {myActiveBid.max_price}）
                <input type="number" value={raisePrice} onChange={(e) => setRaisePrice(e.target.value)}
                       min={myActiveBid.max_price + 1} required />
              </label>
              <button className="btn btn-primary" disabled={!raisePrice}>提价</button>
            </form>
            <button className="btn btn-danger" onClick={() => void withdraw()}>撤回委托（释放冻结）</button>
          </div>
        )}

        {closed && <div className="notice">拍品已结束，不再接受委托、提价或撤回。</div>}
      </section>

      <section className="card">
        <h3>委托簿（他人限价显示为 🔒 隐藏）</h3>
        <table className="table">
          <thead>
            <tr><th>接受序号</th><th>委托人</th><th>限价</th><th>状态</th></tr>
          </thead>
          <tbody>
            {item.bids.map((b) => (
              <tr key={b.bid_id} className={b.is_mine ? "row-mine" : ""}>
                <td>{b.accept_seq}</td>
                <td>{b.wallet_name}{b.is_mine && "（我）"}</td>
                <td>{b.is_mine ? b.max_price : "🔒 隐藏"}</td>
                <td>{BID_STATUS[b.status] ?? b.status}</td>
              </tr>
            ))}
            {item.bids.length === 0 && <tr><td colSpan={4} className="muted">暂无委托</td></tr>}
          </tbody>
        </table>
        <p className="hint">主持人与其他竞拍人都无法看到尚未用到的限价；只有本人能看到自己的限价。</p>
        {user?.is_host && <p className="hint">主持台账号同样看不到他人限价（服务端投影层强制）。</p>}
      </section>
    </div>
  );
}
