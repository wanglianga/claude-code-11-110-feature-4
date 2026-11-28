import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import type {
  FreeRect,
  PackingBoxInfo,
  PackingEventInfo,
  PackingItemInfo,
  PackingPlanInfo,
  PackingSettledTrade,
  PackingWallet,
  PlanPlacement,
} from "../types";

const ITEM_STATUS: Record<string, string> = {
  REGISTERED: "在台待装",
  PACKED: "已实扫入箱",
  SEALED: "已封箱",
  SHIPPED: "已发运",
};
const BOX_STATUS: Record<string, string> = {
  DRAFT: "草稿箱",
  SEALED: "已封箱",
  SHIPPED: "已发运",
};
const BOX_PX = 300; // 100cm 箱在图上占 300px

type Rect = { x: number; y: number; w: number; h: number; label: string; scanned?: boolean };

// 箱俯视图：左下角为原点 (0,0)，x 向右、y 向上；SVG 的 y 轴向下故翻转
function BoxCanvas({
  width,
  height,
  scanned,
  drafts,
  free,
}: {
  width: number;
  height: number;
  scanned: Rect[];
  drafts: Rect[];
  free: FreeRect[];
}) {
  const sx = BOX_PX / width;
  const sy = BOX_PX / height;
  const py = (y: number, h: number) => BOX_PX - (y + h) * sy;
  return (
    <svg className="pack-canvas" viewBox={`0 0 ${BOX_PX} ${BOX_PX}`} role="img">
      <rect x={0} y={0} width={BOX_PX} height={BOX_PX} className="pack-box-border" />
      {free.map((f, i) => (
        <rect
          key={`f${i}`}
          x={f.x * sx}
          y={py(f.y, f.h)}
          width={f.w * sx}
          height={f.h * sy}
          className="pack-free"
        >
          <title>空区 ({f.x},{f.y}) {f.w}×{f.h}</title>
        </rect>
      ))}
      {drafts.map((r, i) => (
        <rect
          key={`d${i}`}
          x={r.x * sx}
          y={py(r.y, r.h)}
          width={r.w * sx}
          height={r.h * sy}
          className="pack-draft"
        >
          <title>草稿（未实扫）{r.label} ({r.x},{r.y}) {r.w}×{r.h}</title>
        </rect>
      ))}
      {scanned.map((r, i) => (
        <g key={`s${i}`}>
          <rect
            x={r.x * sx}
            y={py(r.y, r.h)}
            width={r.w * sx}
            height={r.h * sy}
            className="pack-solid"
          >
            <title>{r.label} 实扫 ({r.x},{r.y}) {r.w}×{r.h}</title>
          </rect>
          <text
            x={r.x * sx + (r.w * sx) / 2}
            y={py(r.y, r.h) + (r.h * sy) / 2}
            className="pack-label"
            textAnchor="middle"
            dominantBaseline="middle"
          >
            {r.label}
          </text>
        </g>
      ))}
    </svg>
  );
}

export default function PackingPage() {
  const { user } = useAuth();
  const [wallets, setWallets] = useState<PackingWallet[]>([]);
  const [walletId, setWalletId] = useState<number | null>(null);
  const [settled, setSettled] = useState<PackingSettledTrade[]>([]);
  const [items, setItems] = useState<PackingItemInfo[]>([]);
  const [boxes, setBoxes] = useState<PackingBoxInfo[]>([]);
  const [plans, setPlans] = useState<PackingPlanInfo[]>([]);
  const [events, setEvents] = useState<PackingEventInfo[]>([]);
  const [strategy, setStrategy] = useState("auto");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [scanForm, setScanForm] = useState<{ box_no: string; item_no: string; x: string; y: string }>({
    box_no: "",
    item_no: "",
    x: "",
    y: "",
  });
  const [correctForm, setCorrectForm] = useState<{ id: number | null; width: string; height: string }>({
    id: null,
    width: "",
    height: "",
  });
  const [regForm, setRegForm] = useState<{ item_no: string; width: string; height: string }>({
    item_no: "",
    width: "60",
    height: "60",
  });

  const load = useCallback(() => {
    if (walletId == null) return;
    api.packingItems(walletId).then(setItems).catch(() => undefined);
    api.packingBoxes(walletId).then(setBoxes).catch(() => undefined);
    api.packingPlans(walletId).then(setPlans).catch(() => undefined);
    api.packingEvents(walletId).then(setEvents).catch(() => undefined);
    api.packingSettledTrades().then(setSettled).catch(() => undefined);
  }, [walletId]);

  useEffect(() => {
    api
      .packingWallets()
      .then((ws) => {
        setWallets(ws);
        setWalletId((prev) => prev ?? (user ? user.wallet_id : ws[0]?.id ?? null));
      })
      .catch(() => undefined);
  }, [user]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [load]);

  const guard = (fn: () => Promise<void>) => async () => {
    setMessage(null);
    try {
      await fn();
      load();
    } catch (err) {
      setMessage({ ok: false, text: err instanceof ApiError ? err.message : "操作失败" });
    }
  };

  const wallet = wallets.find((w) => w.id === walletId);
  const latestPlan = plans[0] ?? null;
  const unregisteredTrades = settled.filter((t) => !t.registered);

  const nextTrade = unregisteredTrades[0] ?? null;
  const doRegister = guard(async () => {
    if (!nextTrade) throw new ApiError(422, "没有待登记的已成交交易");
    const w = Number(regForm.width);
    const h = Number(regForm.height);
    if (!(w > 0 && h > 0)) throw new ApiError(422, "宽高必须为正整数（厘米）");
    const itemNo = regForm.item_no.trim() || `NO-${nextTrade.item_id}-${Math.floor(Math.random() * 9000 + 1000)}`;
    await api.packingRegister({ auction_item_id: nextTrade.item_id, item_no: itemNo, width: w, height: h });
    setMessage({ ok: true, text: `已登记 ${itemNo}` });
    setRegForm({ item_no: "", width: "60", height: "60" });
  });

  const makePlan = guard(async () => {
    if (walletId == null) return;
    const plan = await api.packingPlan(walletId, strategy);
    setMessage({
      ok: plan.feasible,
      text: plan.feasible
        ? `布局已生成：${plan.box_count} 箱 / ${plan.cost} 积分（候选量 ${plan.candidates}）`
        : `布局不可行：${plan.reason ?? ""}`,
    });
  });

  const applyPlan = (plan: PackingPlanInfo) =>
    guard(async () => {
      const res = await api.packingApply(plan.id);
      setMessage({ ok: true, text: `已生成 ${res.boxes.length} 个草稿箱：${res.boxes.map((b) => b.box_no).join("、")}` });
    })();

  const doScan = guard(async () => {
    if (!scanForm.box_no || !scanForm.item_no) throw new ApiError(422, "请填写箱号与物品号");
    const x = scanForm.x === "" ? undefined : Number(scanForm.x);
    const y = scanForm.y === "" ? undefined : Number(scanForm.y);
    const r = await api.packingScan(scanForm.box_no, scanForm.item_no, x, y);
    setMessage({ ok: true, text: `实扫成功：${scanForm.item_no} → ${scanForm.box_no} @ (${r.x},${r.y})` });
    setScanForm({ ...scanForm, item_no: "" });
  });

  const removeItem = (boxNo: string, itemNo: string) =>
    guard(async () => {
      await api.packingRemove(boxNo, itemNo);
      setMessage({ ok: true, text: `已从 ${boxNo} 移除 ${itemNo}` });
    })();

  const seal = (box: PackingBoxInfo) =>
    guard(async () => {
      await api.packingSeal(box.box_no);
      setMessage({ ok: true, text: `${box.box_no} 已封箱，清单冻结` });
    })();

  const unseal = (box: PackingBoxInfo) =>
    guard(async () => {
      await api.packingUnseal(box.box_no);
      setMessage({ ok: true, text: `${box.box_no} 已拆封，可换物后重新检验` });
    })();

  const ship = (box: PackingBoxInfo) =>
    guard(async () => {
      const r = await api.packingShip(box.box_no);
      setMessage({ ok: true, text: `${box.box_no} 已发运，发运号 ${r.shipment_no}` });
    })();

  const doCorrect = guard(async () => {
    if (correctForm.id == null) return;
    const item = items.find((i) => i.id === correctForm.id);
    if (!item) return;
    await api.packingCorrect(item.id, Number(correctForm.width), Number(correctForm.height), item.version);
    setMessage({ ok: true, text: `${item.item_no} 尺寸已更正` });
    setCorrectForm({ id: null, width: "", height: "" });
  });

  const runDemo = guard(async () => {
    const r = await api.packingDemo();
    setWalletId(r.wallet_id);
    setMessage({ ok: true, text: `已生成演示数据：${r.items.map((i) => i.item_no).join("、")}` });
  });

  function boxRects(box: PackingBoxInfo): { scanned: Rect[]; drafts: Rect[] } {
    const scanned: Rect[] = [];
    const drafts: Rect[] = [];
    for (const p of box.placements) {
      const rect = { x: p.x, y: p.y, w: p.w, h: p.h, label: p.item_no };
      if (p.scanned) scanned.push(rect);
      else drafts.push(rect);
    }
    return { scanned, drafts };
  }

  function planRects(placements: PlanPlacement[]): Rect[] {
    return placements.map((p) => ({ x: p.x, y: p.y, w: p.w, h: p.h, label: p.key }));
  }

  return (
    <div className="detail-layout">
      <section className="card">
        <div className="page-head">
          <h2>打包交付站</h2>
          <div className="action-row" style={{ marginTop: 0 }}>
            <label>
              买方
              <select
                value={walletId ?? ""}
                onChange={(e) => setWalletId(Number(e.target.value))}
              >
                {wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              布局路线
              <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
                <option value="auto">自动（取更少箱数）</option>
                <option value="shelf">逐行货架（不回填旧洞）</option>
                <option value="search">角点搜索</option>
              </select>
            </label>
            <button className="btn btn-primary" onClick={makePlan} disabled={walletId == null}>
              生成布局
            </button>
            {user?.is_host && (
              <button className="btn" onClick={runDemo}>
                生成演示实物
              </button>
            )}
          </div>
        </div>
        <p className="hint">
          平面单层 · 不可旋转 · 不可堆叠 · 仅矩形外廓（宽高已含保护包装）· 可共边不可重叠 · 只能同买方合装。
          箱 100×100，每箱 10 积分，最多 2 箱、上限 20 积分。草稿不占实物，扫码才占用。
        </p>
        {message && <div className={message.ok ? "notice" : "error"}>{message.text}</div>}
      </section>

      {/* ---------------- 布局建议 ---------------- */}
      <section className="card">
        <h3>布局建议（实际坐标 / 空区 / 候选量）</h3>
        {!latestPlan && <p className="muted">尚未生成布局。选择买方后点「生成布局」。</p>}
        {latestPlan && (
          <>
            <div className="pack-meta">
              <span>路线 <strong>{latestPlan.strategy}</strong></span>
              <span>箱数 <strong>{latestPlan.box_count}</strong></span>
              <span>费用 <strong>{latestPlan.cost}</strong> 积分</span>
              <span>候选量 <strong>{latestPlan.candidates}</strong></span>
              <span>状态 <strong>{latestPlan.status}</strong></span>
              <span className={latestPlan.feasible ? "ok-text" : "err-text"}>
                {latestPlan.feasible ? "可行" : latestPlan.reason}
              </span>
              {latestPlan.status === "PROPOSED" && latestPlan.feasible && (
                <button className="btn btn-primary" onClick={() => void applyPlan(latestPlan)}>
                  应用为草稿箱
                </button>
              )}
            </div>
            <div className="pack-grid">
              {latestPlan.boxes.map((b) => (
                <div key={b.index} className="pack-card">
                  <h4>建议箱 #{b.index + 1}</h4>
                  <BoxCanvas
                    width={100}
                    height={100}
                    scanned={[]}
                    drafts={planRects(b.placements)}
                    free={b.free}
                  />
                  <ul className="pack-list">
                    {b.placements.map((p) => (
                      <li key={p.key}>
                        {p.key}: ({p.x},{p.y}) {p.w}×{p.h}
                      </li>
                    ))}
                  </ul>
                  <p className="hint">剩余空区：{b.free.map((f) => `(${f.x},${f.y}) ${f.w}×${f.h}`).join("；") || "无"}</p>
                </div>
              ))}
            </div>
          </>
        )}
      </section>

      {/* ---------------- 扫码操作 ---------------- */}
      <section className="card">
        <h3>扫码入箱 / 封箱 / 发运</h3>
        <form
          className="action-row"
          onSubmit={(e) => {
            e.preventDefault();
            void doScan();
          }}
        >
          <label>
            箱号
            <input
              value={scanForm.box_no}
              onChange={(e) => setScanForm({ ...scanForm, box_no: e.target.value })}
              placeholder="BOX-……"
              required
            />
          </label>
          <label>
            物品号（实扫条码）
            <input
              value={scanForm.item_no}
              onChange={(e) => setScanForm({ ...scanForm, item_no: e.target.value })}
              placeholder="NO-……"
              required
            />
          </label>
          <label>
            实扫 X（可空）
            <input
              type="number"
              value={scanForm.x}
              onChange={(e) => setScanForm({ ...scanForm, x: e.target.value })}
              placeholder="自动"
            />
          </label>
          <label>
            实扫 Y（可空）
            <input
              type="number"
              value={scanForm.y}
              onChange={(e) => setScanForm({ ...scanForm, y: e.target.value })}
              placeholder="自动"
            />
          </label>
          <button className="btn btn-primary">实扫入箱</button>
        </form>
        <p className="hint">
          扫码只认物品号（出价记录不能当实物）；省略坐标时采用草稿位置。越界 1 厘米或与箱内货物重叠都会被拒绝。
        </p>

        <div className="pack-grid">
          {boxes.map((box) => {
            const { scanned, drafts } = boxRects(box);
            return (
              <div key={box.id} className="pack-card">
                <div className="item-title-row">
                  <h4>{box.box_no}</h4>
                  <span className={`badge badge-${box.status.toLowerCase()}`}>
                    {BOX_STATUS[box.status] ?? box.status}
                  </span>
                </div>
                <p className="hint">
                  买方 {box.wallet_name} · {box.price} 积分 · 实扫 {box.scanned_count}/{box.total_count}
                  {box.manifest_hash && ` · 清单哈希 ${box.manifest_hash.slice(0, 10)}…`}
                </p>
                <BoxCanvas
                  width={box.box_width}
                  height={box.box_height}
                  scanned={scanned}
                  drafts={drafts}
                  free={box.free}
                />
                <ul className="pack-list">
                  {box.placements.map((p) => (
                    <li key={p.item_no} className={p.scanned ? "" : "muted"}>
                      {p.item_no}: ({p.x},{p.y}) {p.w}×{p.h} {p.scanned ? "✓实扫" : "草稿"}
                      {box.status === "DRAFT" && (
                        <button
                          className="btn btn-danger mini"
                          onClick={() => void removeItem(box.box_no, p.item_no)}
                        >
                          移除
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
                <div className="action-row">
                  {box.status === "DRAFT" && (
                    <button className="btn btn-primary" onClick={() => void seal(box)}>
                      封箱（以实扫清单为准）
                    </button>
                  )}
                  {box.status === "SEALED" && (
                    <>
                      <button className="btn btn-primary" onClick={() => void ship(box)}>
                        发运（实扫+封箱清单）
                      </button>
                      <button className="btn" onClick={() => void unseal(box)}>
                        拆封换物
                      </button>
                    </>
                  )}
                  {box.status === "SHIPPED" && <span className="ok-text">已发运，清单锁定</span>}
                </div>
              </div>
            );
          })}
          {boxes.length === 0 && <p className="muted">当前买方暂无箱。先生成并应用布局。</p>}
        </div>
      </section>

      {/* ---------------- 实物清单 ---------------- */}
      <div className="detail-layout two-col">
        <section className="card">
          <h3>在台实物（唯一物品号 / 成交归属 / 尺寸）</h3>
          {nextTrade ? (
            <form
              className="action-row"
              onSubmit={(e) => {
                e.preventDefault();
                void doRegister();
              }}
            >
              <span className="hint">
                登记下一件成交单：{nextTrade.item_title}（{nextTrade.wallet_name} · 成交 {nextTrade.sale_price}）
              </span>
              <label>
                物品号（留空自动生成）
                <input
                  value={regForm.item_no}
                  onChange={(e) => setRegForm({ ...regForm, item_no: e.target.value })}
                  placeholder="NO-……"
                />
              </label>
              <label>
                宽(cm)
                <input type="number" min={1} value={regForm.width}
                  onChange={(e) => setRegForm({ ...regForm, width: e.target.value })} />
              </label>
              <label>
                高(cm)
                <input type="number" min={1} value={regForm.height}
                  onChange={(e) => setRegForm({ ...regForm, height: e.target.value })} />
              </label>
              <button className="btn btn-primary">登记实物</button>
            </form>
          ) : (
            <p className="hint">没有待登记的已成交交易（出价记录不能当实物）。</p>
          )}
          <table className="table">
            <thead>
              <tr><th>物品号</th><th>成交单</th><th>买方</th><th>尺寸</th><th>状态</th><th>箱</th><th>更正</th></tr>
            </thead>
            <tbody>
              {items.map((it) => (
                <tr key={it.id}>
                  <td>{it.item_no}</td>
                  <td>{it.auction_title}（{it.sale_price}）</td>
                  <td>{it.wallet_name}</td>
                  <td>{it.width}×{it.height}</td>
                  <td>{ITEM_STATUS[it.status] ?? it.status}</td>
                  <td>{it.box_no ?? "—"}</td>
                  <td>
                    <button
                      className="btn mini"
                      onClick={() =>
                        setCorrectForm({ id: it.id, width: String(it.width), height: String(it.height) })
                      }
                    >
                      更正尺寸
                    </button>
                  </td>
                </tr>
              ))}
              {items.length === 0 && <tr><td colSpan={7} className="muted">暂无实物</td></tr>}
            </tbody>
          </table>
          {correctForm.id != null && (
            <form
              className="action-row"
              onSubmit={(e) => {
                e.preventDefault();
                void doCorrect();
              }}
            >
              <label>宽<input type="number" value={correctForm.width}
                onChange={(e) => setCorrectForm({ ...correctForm, width: e.target.value })} /></label>
              <label>高<input type="number" value={correctForm.height}
                onChange={(e) => setCorrectForm({ ...correctForm, height: e.target.value })} /></label>
              <button className="btn btn-primary">提交更正（旧版本/封箱后会被拒）</button>
              <button type="button" className="btn" onClick={() => setCorrectForm({ id: null, width: "", height: "" })}>
                取消
              </button>
            </form>
          )}
        </section>

        <section className="card">
          <h3>操作流水（核对成交物 / 箱内容 / 布局 / 交接）</h3>
          <table className="table">
            <thead><tr><th>操作</th><th>说明</th><th>时间</th></tr></thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id}>
                  <td>{e.kind}</td>
                  <td>{e.detail}</td>
                  <td>{new Date(e.created_at).toLocaleString("zh-CN", { hour12: false })}</td>
                </tr>
              ))}
              {events.length === 0 && <tr><td colSpan={3} className="muted">暂无操作</td></tr>}
            </tbody>
          </table>
        </section>
      </div>

      <section className="card">
        <h3>历史布局</h3>
        <table className="table">
          <thead>
            <tr><th>#</th><th>路线</th><th>箱数</th><th>费用</th><th>候选量</th><th>可行</th><th>状态</th><th>时间</th></tr>
          </thead>
          <tbody>
            {plans.map((p) => (
              <tr key={p.id}>
                <td>{p.id}</td><td>{p.strategy}</td><td>{p.box_count}</td><td>{p.cost}</td>
                <td>{p.candidates}</td><td>{p.feasible ? "是" : "否"}</td><td>{p.status}</td>
                <td>{new Date(p.created_at).toLocaleString("zh-CN", { hour12: false })}</td>
              </tr>
            ))}
            {plans.length === 0 && <tr><td colSpan={8} className="muted">暂无布局</td></tr>}
          </tbody>
        </table>
        {wallet && <p className="hint">当前买方：{wallet.name}；仅在台待装（REGISTERED）的实物参与新布局。</p>}
      </section>
    </div>
  );
}
