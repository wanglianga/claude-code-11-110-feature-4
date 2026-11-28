import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../auth";
import { ApiError } from "../api";

const ACCOUNTS = [
  ["host", "host123", "主持人"],
  ["alice", "alice123", "竞拍人甲"],
  ["bob", "bob123", "竞拍人乙"],
  ["carol", "carol123", "竞拍人丙"],
  ["dave", "dave123", "竞拍人丁（500 积分）"],
];

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("alice");
  const [password, setPassword] = useState("alice123");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await login(username, password);
      navigate("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "登录失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <form className="card login-card" onSubmit={submit}>
        <h2>登录模拟竞拍平台</h2>
        <p className="hint">全部账号为本地虚构测试账号，积分仅为模拟数字。</p>
        <label>用户名
          <input value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label>密码
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {error && <div className="error">{error}</div>}
        <button className="btn btn-primary" disabled={busy}>{busy ? "登录中…" : "登录"}</button>
        <div className="account-list">
          {ACCOUNTS.map(([u, p, label]) => (
            <button
              type="button"
              key={u}
              className="chip"
              onClick={() => {
                setUsername(u);
                setPassword(p);
              }}
            >
              {label}（{u}）
            </button>
          ))}
        </div>
      </form>
    </div>
  );
}
