import { useState } from "react";
import { useAuth } from "../state/auth";
import { BrandMark } from "../components/Layout";
import { ErrorBanner } from "../components/ui";

export default function LoginPage() {
  const { login, signup } = useAuth();
  const [mode, setMode] = useState<"login" | "signup">("login");
  const isSignup = mode === "signup";
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await (isSignup ? signup : login)(username, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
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
          <p>{isSignup ? "Create an account for your private finance assistant." : "Sign in to your private finance assistant."}</p>
        </div>
        {error && <ErrorBanner message={error} />}
        <label className="field">
          Username
          <input
            className="input"
            autoComplete="username"
            autoFocus
            required
            {...(isSignup && { pattern: "[A-Za-z0-9][A-Za-z0-9_.\\-]{2,29}", title: "3-30 letters, numbers, dots, dashes or underscores" })}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
          {isSignup && <span className="small muted">3-30 characters: letters, numbers, . _ -</span>}
        </label>
        <label className="field">
          Password
          <input
            className="input"
            type="password"
            autoComplete={isSignup ? "new-password" : "current-password"}
            required
            maxLength={128}
            {...(isSignup && { minLength: 8 })}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {isSignup && <span className="small muted">8-128 characters</span>}
        </label>
        <button className="btn btn-primary" disabled={busy} style={{ padding: "11px 14px" }}>
          {isSignup ? (busy ? "Creating account…" : "Create account") : busy ? "Signing in…" : "Sign in"}
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => {
            setMode(isSignup ? "login" : "signup");
            setError(null);
          }}
        >
          {isSignup ? "Have an account? Sign in" : "New here? Create an account"}
        </button>
        <p className="small muted" style={{ textAlign: "center" }}>
          Everything runs on your machine. Your data never leaves it.
        </p>
      </form>
    </div>
  );
}
