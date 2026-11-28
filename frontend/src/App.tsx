import { Navigate, Route, Routes, Link, useNavigate } from "react-router-dom";
import { useAuth } from "./auth";
import LoginPage from "./pages/LoginPage";
import MarketPage from "./pages/MarketPage";
import ItemDetailPage from "./pages/ItemDetailPage";
import WalletPage from "./pages/WalletPage";
import HostConsolePage from "./pages/HostConsolePage";
import TradesPage from "./pages/TradesPage";
import PackingPage from "./pages/PackingPage";
import ClockBar from "./components/ClockBar";
import type { ReactNode } from "react";

function RequireAuth({ children, hostOnly }: { children: ReactNode; hostOnly?: boolean }) {
  const { user } = useAuth();
  if (!user) return <Navigate to="/login" replace />;
  if (hostOnly && !user.is_host) return <Navigate to="/" replace />;
  return <>{children}</>;
}

export default function App() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  return (
    <div className="app-shell">
      <header className="topbar">
        <Link to="/" className="brand">社团积分模拟竞拍</Link>
        <nav className="nav">
          <Link to="/">行情大厅</Link>
          <Link to="/wallet">我的钱包/预留</Link>
          <Link to="/trades">成交单</Link>
          <Link to="/packing">打包交付站</Link>
          {user?.is_host && <Link to="/host">主持台</Link>}
        </nav>
        <div className="topbar-right">
          <ClockBar />
          {user && (
            <button
              className="btn btn-ghost"
              onClick={() => {
                logout();
                navigate("/login");
              }}
            >
              退出（{user.name}）
            </button>
          )}
        </div>
      </header>
      <main className="content">
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/" element={<RequireAuth><MarketPage /></RequireAuth>} />
          <Route path="/items/:id" element={<RequireAuth><ItemDetailPage /></RequireAuth>} />
          <Route path="/wallet" element={<RequireAuth><WalletPage /></RequireAuth>} />
          <Route path="/trades" element={<RequireAuth><TradesPage /></RequireAuth>} />
          <Route path="/packing" element={<RequireAuth><PackingPage /></RequireAuth>} />
          <Route path="/host" element={<RequireAuth hostOnly><HostConsolePage /></RequireAuth>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
      <footer className="footer">
        本地虚构资料 · 积分无现金价值 · 不接支付或真实拍卖 · 限价仅本人可见，主持人不可偷看
      </footer>
    </div>
  );
}
