import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import type { ItemInfo } from "../types";

const STATUS_TEXT: Record<string, string> = {
  OPEN: "竞拍中",
  SETTLING: "结算中",
  SETTLED: "已成交",
  UNSOLD: "流拍",
};

export default function MarketPage() {
  const [items, setItems] = useState<ItemInfo[]>([]);
  const [error, setError] = useState("");

  const load = () => api.items().then(setItems).catch((e) => setError(String(e)));
  useEffect(() => {
    load();
    const timer = setInterval(load, 3000); // 行情轮询；公开投影不含他人限价
    return () => clearInterval(timer);
  }, []);

  return (
    <div>
      <div className="page-head">
        <h2>行情大厅（公开行情隐藏全部未成交限价）</h2>
        <button className="btn" onClick={load}>刷新</button>
      </div>
      {error && <div className="error">{error}</div>}
      <div className="grid">
        {items.map((item) => (
          <Link to={`/items/${item.id}`} key={item.id} className="card item-card">
            <div className="item-title-row">
              <h3>{item.title}</h3>
              <span className={`badge badge-${item.status.toLowerCase()}`}>{STATUS_TEXT[item.status]}</span>
            </div>
            <p className="muted">{item.description}</p>
            <dl className="kv">
              <div><dt>起价 / 增幅</dt><dd>{item.start_price} / {item.increment}</dd></div>
              <div><dt>截止（虚拟时间）</dt><dd>{new Date(item.deadline).toLocaleString("zh-CN", { hour12: false })}</dd></div>
              <div><dt>当前领先价</dt><dd><strong>{item.leading_price ?? "—"}</strong></dd></div>
              <div><dt>领先人</dt><dd>{item.leader_name ?? "—"}（{item.active_bid_count} 份有效委托）</dd></div>
              {item.status === "SETTLED" && (
                <div><dt>成交价 / 得主</dt><dd>{item.sale_price} · {item.winner_name}</dd></div>
              )}
              {item.status === "UNSOLD" && <div><dt>结果</dt><dd>无有效委托，流拍</dd></div>}
            </dl>
          </Link>
        ))}
      </div>
    </div>
  );
}
