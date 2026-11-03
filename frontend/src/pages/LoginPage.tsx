import { useState } from "react";
import { useAuth } from "../state/auth";
import { BrandMark } from "../components/Layout";
import { ErrorBanner } from "../components/ui";

type Mode = "login" | "signup" | "verify";

export default function LoginPage() {
  const { login, signup, verifySignup, resendCode } = useAuth();
  const [mode, setMode] = useState<Mode>("login");
  const isSignup = mode === "signup";
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  // Where the code went, as the server normalized it.
  const [sentTo, setSentTo] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
    setBusy(false);
  };

  const switchMode = (next: Mode) => {
    setMode(next);
    setError(null);
    setNotice(null);
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (mode === "login") return run(() => login(username, password));
    if (mode === "signup")
      return run(async () => {
        setSentTo(await signup(username, email, password));
        setCode("");
        setMode("verify");
      });
    return run(() => verifySignup(sentTo, code));
  };

  const resend = () =>
    run(async () => {
      await resendCode(sentTo);
      setNotice(`A new code is on its way to ${sentTo}.`);
    });

  if (mode === "verify") {
    return (
      <div className="login-page">
        <form className="login-card" onSubmit={submit}>
          <div className="brand-mark" style={{ width: 44, height: 44, borderRadius: 12 }}>
            <BrandMark size={24} />
          </div>
          <div>
            <h1>Check your email</h1>
            <p>
              We sent a 6-digit code to <strong>{sentTo}</strong>. Enter it below to finish creating your account.
            </p>
          </div>
          {error && <ErrorBanner message={error} />}
          {notice && <p className="small muted">{notice}</p>}
          <label className="field">
            Verification code
            <input
              className="input"
              autoComplete="one-time-code"
              inputMode="numeric"
              autoFocus
              required
              pattern="[0-9]{6}"
              maxLength={6}
              title="The 6-digit code from the email"
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
              style={{ letterSpacing: "0.4em", fontSize: 18, textAlign: "center" }}
            />
            <span className="small muted">The code expires in 10 minutes.</span>
          </label>
          <button className="btn btn-primary" disabled={busy} style={{ padding: "11px 14px" }}>
            {busy ? "Verifying…" : "Verify and create account"}
          </button>
          <button type="button" className="btn" disabled={busy} onClick={resend}>
            Send a new code
          </button>
          <button type="button" className="btn" disabled={busy} onClick={() => switchMode("signup")}>
            Use a different email
          </button>
        </form>
      </div>
    );
  }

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
        {isSignup && (
          <label className="field">
            Email
            <input
              className="input"
              type="email"
              autoComplete="email"
              required
              maxLength={254}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
            <span className="small muted">We'll send a code to confirm it.</span>
          </label>
        )}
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
          {isSignup ? (busy ? "Sending code…" : "Create account") : busy ? "Signing in…" : "Sign in"}
        </button>
        <button type="button" className="btn" onClick={() => switchMode(isSignup ? "login" : "signup")}>
          {isSignup ? "Have an account? Sign in" : "New here? Create an account"}
        </button>
        <p className="small muted" style={{ textAlign: "center" }}>
          Everything runs on your machine. Your data never leaves it.
        </p>
      </form>
    </div>
  );
}
