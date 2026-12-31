import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { useApi } from "../App";

export default function SignIn() {
  useApi();
  const nav = useNavigate();
  const [tab, setTab] = useState<"create" | "signin">("create");
  const [login, setLogin] = useState(""), [password, setPassword] = useState(""), [name, setName] = useState(""), [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const live = api.mode === "live";
  // keep looking while no vault answers, so starting it is enough: no reload needed
  useEffect(() => { if (live) setError(null); }, [live]);
  useEffect(() => {
    if (live) return;
    const t = setInterval(() => { api.probe(); }, 3000);
    return () => clearInterval(t);
  }, [live]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!live) { setError("Your vault isn't running on this computer, so there is nothing to sign in to yet. Start it, then check again."); return; }
    if (tab === "create" && password.length < 10) { setError("Use a passphrase of at least 10 characters."); return; }
    setBusy(true);
    try {
      if (tab === "create") await api.register(login, password, name, email); else await api.login(login, password);
      nav("/app");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed. Check the username and passphrase.");
    } finally { setBusy(false); }
  }

  return (
    <div className="signin">
      <div className="panel enter">
        <h1>{tab === "create" ? "Create your vault" : "Unlock your vault"}</h1>
        <p className="sub" style={{ marginTop: "0.6rem" }}>
          Your name and email are encrypted with your passphrase and stay on this computer. Research sees only a random subject number.
        </p>
        <div className="tabs" role="tablist" aria-label="Account">
          <button role="tab" aria-selected={tab === "create"} onClick={() => setTab("create")}>New vault</button>
          <button role="tab" aria-selected={tab === "signin"} onClick={() => setTab("signin")}>I have one</button>
        </div>
        <form onSubmit={submit}>
          <div className="field">
            <label htmlFor="login">Username</label>
            <input id="login" autoComplete="username" required minLength={3} value={login} onChange={(e) => setLogin(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="pw">Passphrase</label>
            <input id="pw" type="password" autoComplete={tab === "create" ? "new-password" : "current-password"} required value={password} onChange={(e) => setPassword(e.target.value)} />
            {tab === "create" && <span className="hint">At least 10 characters. It unlocks your vault, so it can't be reset.</span>}
          </div>
          {tab === "create" && (
            <>
              <div className="field">
                <label htmlFor="name">Your name <span className="muted">(optional)</span></label>
                <input id="name" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="email">Email <span className="muted">(optional)</span></label>
                <input id="email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
            </>
          )}
          {error && <p className="error" role="alert">{error}</p>}
          <div className="row" style={{ marginTop: "1.3rem" }}>
            <button className="btn" type="submit" disabled={busy}>{busy ? "Unlocking" : tab === "create" ? "Create vault" : "Unlock"}</button>
            {!live && <button className="btn quiet" type="button" onClick={() => { setError(null); api.probe(); }}>Check again</button>}
          </div>
          <p className="small muted" style={{ marginTop: "1rem" }}>
            {live ? <>Connected to your vault at {api.base.replace(/^https?:\/\//, "")}.</> :
              api.mode === "unknown" ? "Looking for your vault on this computer." :
                api.blocked === "denied" ? <>Your browser is blocking this site from reaching the vault on this computer. Click the icon at the left of the address bar, open the site's permissions, and set <b>Local network access</b> to Allow. Then reload.</> :
                <>Looking for your vault on this computer. Start it with <b>scripts\start-vault.cmd</b> in the tidewell folder; this page connects by itself once it is running. When the browser asks to let this site reach devices on your network, allow it: that is how it talks to the vault.</>}
          </p>
        </form>
      </div>
    </div>
  );
}
