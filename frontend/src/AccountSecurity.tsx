import { useState, type FormEvent } from "react";
import { resendVerification, resetPassword } from "./api";

type Props = { children: React.ReactNode; title: string };

function Screen({ title, children }: Props) {
  return (
    <div className="auth-screen">
      <main className="auth-main" id="main-content">
        <div className="auth-container">
          <section className="auth-card" aria-labelledby="security-title">
            <div className="auth-intro">
              <h1 id="security-title">{title}</h1>
            </div>
            {children}
          </section>
        </div>
      </main>
    </div>
  );
}

export function ResetPasswordScreen({
  token,
  onDone,
}: {
  token: string;
  onDone: () => void;
}) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (password.length < 12) {
      setError("Use at least 12 characters.");
      return;
    }
    setBusy(true);
    try {
      await resetPassword(token, password);
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Try again.");
    } finally {
      setBusy(false);
    }
  };
  if (done)
    return (
      <Screen title="Password updated">
        <p role="status">
          Your password was changed and every device was signed out.
        </p>
        <button className="button primary auth-submit" onClick={onDone}>
          Sign in
        </button>
      </Screen>
    );
  return (
    <Screen title="Choose a new password">
      <form className="auth-form" onSubmit={submit} noValidate>
        <label>
          New password
          <input
            type="password"
            name="password"
            autoComplete="new-password"
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
              setError("");
            }}
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button className="button primary auth-submit" disabled={busy}>
          Update password
        </button>
      </form>
    </Screen>
  );
}

export function UnverifiedScreen({
  email,
  notice,
  onRecheck,
  onLogout,
}: {
  email: string;
  notice: string;
  onRecheck: () => Promise<void>;
  onLogout: () => void;
}) {
  const [message, setMessage] = useState(notice);
  const [busy, setBusy] = useState(false);
  const act = async (action: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      await action();
      setMessage(ok);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Try again.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Screen title="Confirm your email">
      <p>
        We sent a confirmation link to <strong>{email}</strong>. Open it to
        start using your workspace.
      </p>
      {message && <p role="status">{message}</p>}
      <button
        className="button primary auth-submit"
        disabled={busy}
        onClick={() => void act(onRecheck, "Still waiting for confirmation.")}
      >
        I have confirmed
      </button>
      <button
        className="button auth-submit"
        disabled={busy}
        onClick={() =>
          void act(resendVerification, "A new link is on its way.")
        }
      >
        Resend email
      </button>
      <button className="button auth-submit" onClick={onLogout}>
        Sign out
      </button>
    </Screen>
  );
}
