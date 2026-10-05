import { useState } from "react";
import { useAuth } from "../state/auth";
import { BrandMark } from "../components/Layout";
import { ErrorBanner } from "../components/ui";

export default function LoginPage() {
  const { login } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't sign in.");
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <form className="login-card" onSubmit={submit}>
        <div className="brand-mark" style={{ width: 44, height: 44, borderRadius: 12 }}>
          <BrandMark size={24} />
        </div>
        <div>
          <h1>Welcome to Selfonomics</h1>
          <p>Sign in to your private finance assistant.</p>
        </div>
        {error && <ErrorBanner message={error} />}
        <label className="field">
          Username
          <input className="input" autoComplete="username" autoFocus required value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label className="field">
          Password
          <input
            className="input"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        <button className="btn btn-primary" disabled={busy} style={{ padding: "11px 14px" }}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="small muted" style={{ textAlign: "center" }}>
          Everything runs on your machine. Your data never leaves it.
        </p>
      </form>
    </div>
  );
}
