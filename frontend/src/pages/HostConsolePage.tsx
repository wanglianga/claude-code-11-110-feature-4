import { useEffect, useState } from "react";
import { api, ApiError, newIdemKey } from "../api";
import type { ClockInfo, ItemInfo } from "../types";

export default function HostConsolePage() {
  const [items, setItems] = useState<ItemInfo[]>([]);
  const [clock, setClock] = useState<ClockInfo | null>(null);
  const [form, setForm] = useState({ title: "", description: "", start_price: 100, increment: 10, duration_seconds: 600 });
  const [advanceSec, setAdvanceSec] = useState(60);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const load = () => {
    api.items().then(setItems).catch(() => undefined);
    api.clock().then(setClock).catch(() => undefined);
  };
  useEffect(() => {
    load();
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, []);

  const guard = (fn: () => Promise<void>) => async () => {
    setMessage(null);
    try {
      await fn();
      load();
      setMessage({ ok: true, text: "操作成功" });
    } catch (err) {
      setMessage({ ok: false, text: err instanceof ApiError ? err.message : "操作失败" });
    }
  };

  const create = guard(async () => {
    await api.createItem({ ...form, idem_key: newIdemKey() });
    setForm({ ...form, title: "", description: "" });
  });

  return (
    <div className="detail-layout">
      <section className="card">
        <h2>主持台</h2>
        {message && <div className={message.ok ? "notice" : "error"}>{message.text}</div>}

        <h3>模拟时钟</h3>
        <p className="hint">
          当前虚拟时间：{clock ? new Date(clock.now_virtual).toLocaleString("zh-CN", { hour12: false }) : "…"}
          {clock?.paused && "（已暂停）"}
        </p>
        <div className="action-row">
          <label>快进秒数 <input type="number" value={advanceSec} min={1}
                                  onChange={(e) => setAdvanceSec(Number(e.target.value))} /></label>
          <button className="btn btn-primary" onClick={() => void guard(async () => { await api.advance(advanceSec); })()}>快进（到截止先结算）</button>
          <button className="btn" onClick={() => void guard(async () => { await api.pause(!clock?.paused); })()}>
            {clock?.paused ? "恢复时钟" : "暂停时钟"}
          </button>
        </div>

        <h3>新设拍品</h3>
        <form className="host-form" onSubmit={(e) => { e.preventDefault(); void create(); }}>
          <label>标题 <input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required /></label>
          <label>描述 <input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
          <label>起价 <input type="number" min={1} value={form.start_price}
                              onChange={(e) => setForm({ ...form, start_price: Number(e.target.value) })} /></label>
          <label>固定增幅 <input type="number" min={1} value={form.increment}
                                  onChange={(e) => setForm({ ...form, increment: Number(e.target.value) })} /></label>
          <label>持续秒数 <input type="number" min={1} value={form.duration_seconds}
                                  onChange={(e) => setForm({ ...form, duration_seconds: Number(e.target.value) })} /></label>
          <button className="btn btn-primary">创建拍品（幂等）</button>
        </form>
      </section>

      <section className="card">
        <h3>拍品总览（主持人同样看不到他人限价）</h3>
        <table className="table">
          <thead>
            <tr><th>ID</th><th>标题</th><th>起价/增幅</th><th>截止(虚拟)</th><th>状态</th><th>版本</th><th>领先价</th><th>成交</th></tr>
          </thead>
          <tbody>
            {items.map((i) => (
              <tr key={i.id}>
                <td>{i.id}</td><td>{i.title}</td><td>{i.start_price}/{i.increment}</td>
                <td>{new Date(i.deadline).toLocaleString("zh-CN", { hour12: false })}</td>
                <td>{i.status}</td><td>v{i.version}</td><td>{i.leading_price ?? "—"}</td>
                <td>{i.sale_price != null ? `${i.sale_price} → ${i.winner_name}` : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
