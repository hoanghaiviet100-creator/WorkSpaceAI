import { useEffect, useState } from "react";
import App from "./App";
import Auth, { type AuthMode } from "./Auth";
import { ResetPasswordScreen, UnverifiedScreen } from "./AccountSecurity";
import {
  clearSession,
  hasSession,
  listNotes,
  exchangeOAuthCode,
  signOut,
  verifyEmail,
  whoAmI,
  type StoredNote,
} from "./api";

export type Account = {
  id: string;
  name: string;
  email?: string;
  auth_providers?: string[];
  gmail_send_authorized?: boolean;
  notes: StoredNote[];
};

export default function AccountApp() {
  const [account, setAccount] = useState<Account>();
  const [loading, setLoading] = useState(hasSession);
  const [error, setError] = useState("");
  const [oauthError, setOauthError] = useState("");
  const [mode, setMode] = useState<AuthMode>("signin");
  const [resetToken, setResetToken] = useState("");
  const [unverified, setUnverified] = useState("");
  const [notice, setNotice] = useState("");
  const load = async () => {
    const user = await whoAmI();
    if (user.email_verification_required && user.email_verified === false) {
      setUnverified(user.email ?? "");
      setError("");
      return;
    }
    setUnverified("");
    const notes = await listNotes();
    setError("");
    setAccount({ ...user, notes });
  };
  useEffect(() => {
    const ended = () => {
      setAccount(undefined);
      setError("");
      setMode("signin");
    };
    window.addEventListener("workspace-session-ended", ended);
    const hashParams = new URLSearchParams(
      window.location.hash.replace(/^#/, ""),
    );
    const oauthCode = hashParams.get("oauth_code");
    const authError = hashParams.get("auth_error");
    const resetLink = hashParams.get("reset_password");
    const verifyLink = hashParams.get("verify_email");
    const clearHash = () =>
      window.history.replaceState(
        null,
        "",
        window.location.pathname + window.location.search,
      );
    if (resetLink) {
      clearHash();
      setResetToken(resetLink);
      setLoading(false);
    } else if (verifyLink) {
      clearHash();
      setLoading(true);
      void verifyEmail(verifyLink)
        .then(() => setNotice("Email confirmed. You can continue."))
        .catch((err) => setNotice(err.message))
        .then(() => (hasSession() ? load() : undefined))
        .catch(() => {})
        .finally(() => setLoading(false));
    } else if (oauthCode) {
      window.history.replaceState(
        null,
        "",
        window.location.pathname + window.location.search,
      );
      setLoading(true);
      void exchangeOAuthCode(oauthCode)
        .then(load)
        .catch((err) => {
          if (hasSession()) setError(err.message);
        })
        .finally(() => setLoading(false));
    } else if (authError) {
      setOauthError(authError);
      window.history.replaceState(
        null,
        "",
        window.location.pathname + window.location.search,
      );
    } else if (hasSession()) {
      void load()
        .catch((err) => {
          if (hasSession()) setError(err.message);
        })
        .finally(() => setLoading(false));
    }
    return () => window.removeEventListener("workspace-session-ended", ended);
  }, []);
  const logout = async () => {
    await signOut();
    clearSession();
    setAccount(undefined);
    setMode("signin");
    location.hash = "home";
  };
  if (loading) return <p role="status">Opening workspace…</p>;
  if (resetToken)
    return (
      <ResetPasswordScreen
        token={resetToken}
        onDone={() => {
          setResetToken("");
          setMode("signin");
        }}
      />
    );
  if (unverified)
    return (
      <UnverifiedScreen
        email={unverified}
        notice={notice}
        onRecheck={load}
        onLogout={logout}
      />
    );
  if (error)
    return (
      <main>
        <p role="alert">{error}</p>
        <button onClick={() => location.reload()}>Retry</button>
      </main>
    );
  if (!account)
    return (
      <Auth
        mode={mode}
        onModeChange={setMode}
        onClose={() => setMode("signin")}
        onHome={() => setMode("signin")}
        onPreview={() => {}}
        onAuthenticated={load}
        initialError={oauthError}
      />
    );
  return <App key={account.id} account={account} onLogout={logout} />;
}
