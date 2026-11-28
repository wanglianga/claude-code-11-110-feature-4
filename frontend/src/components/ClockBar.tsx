import { useEffect, useState } from "react";
import { api } from "../api";
import type { ClockInfo } from "../types";

export default function ClockBar() {
  const [clock, setClock] = useState<ClockInfo | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () => api.clock().then((c) => alive && setClock(c)).catch(() => undefined);
    load();
    const timer = setInterval(load, 2000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  if (!clock) return <span className="clock-bar">模拟时钟加载中…</span>;
  return (
    <span className="clock-bar" title="服务端模拟时钟，到截止先结算再拒新报">
      🕓 虚拟时间 {new Date(clock.now_virtual).toLocaleString("zh-CN", { hour12: false })}
      {clock.paused && <em className="paused">已暂停</em>}
    </span>
  );
}
