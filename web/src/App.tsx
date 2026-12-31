import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import Stage from "./three/Stage";
import { getStage, setStage, useStage, type Quality, type ShotName, SHOTS } from "./three/store";
import { api } from "./api/client";
import { Icon } from "./ui/icons";
import Landing from "./pages/Landing";
import SignIn from "./pages/SignIn";
import Shell from "./pages/app/Shell";
import Overview from "./pages/app/Overview";
import Devices from "./pages/app/Devices";
import Consent from "./pages/app/Consent";
import Sync from "./pages/app/Sync";
import Outbox from "./pages/app/Outbox";
import Assistant from "./pages/app/Assistant";

export function useApi() {
  return useSyncExternalStore((f) => api.onChange(f), () => `${api.mode}|${api.token}|${api.subject}`);
}

function shotFor(path: string): ShotName | null {
  if (path === "/signin") return "signin";
  if (!path.startsWith("/app")) return null;
  const seg = path.split("/")[2] || "overview";
  return (seg in SHOTS ? seg : "overview") as ShotName;
}

/** Turns routes into scene + shot, and runs the letterbox cut between them. */
function useDirector() {
  const { pathname } = useLocation();
  const [cut, setCut] = useState(false);
  const first = useRef(true);
  useEffect(() => {
    const shot = shotFor(pathname);
    const scene = shot ? "studio" : "world";
    const prev = getStage();
    if (!first.current && prev.scene !== scene) {
      // a scene change is a hard cut: close the bars, swap the set behind them, open
      setCut(true);
      const t = setTimeout(() => { setStage({ scene, ...(shot ? { shot } : {}) }); setTimeout(() => setCut(false), 260); }, 520);
      return () => clearTimeout(t);
    }
    first.current = false;
    setStage({ scene, ...(shot ? { shot } : {}) });
    if (shot && SHOTS[shot].device !== "watch") setStage({ device: SHOTS[shot].device });
    window.scrollTo(0, 0);
  }, [pathname]);
  return { cut, pathname };
}

function TopBar() {
  const { quality } = useStage();
  const { pathname } = useLocation();
  useApi();
  const inApp = pathname.startsWith("/app");
  return (
    <header className="topbar">
      <Link to="/" className="brand" aria-label="Tidewell home"><Icon.mark />Tidewell</Link>
      {!inApp && (
        <nav aria-label="Site">
          <a href="#/" onClick={(e) => { e.preventDefault(); document.getElementById("ways")?.scrollIntoView({ behavior: "smooth" }); }}>How it works</a>
          <a href="#/" onClick={(e) => { e.preventDefault(); document.getElementById("boundary")?.scrollIntoView({ behavior: "smooth" }); }}>Privacy</a>
          <Link to={api.signedIn ? "/app" : "/signin"}>{api.signedIn ? "Open your vault" : "Sign in"}</Link>
        </nav>
      )}
      <label className="quality" style={inApp ? { marginLeft: "auto" } : undefined}>
        <span>Rendering</span>
        <select value={quality} onChange={(e) => setStage({ quality: e.target.value as Quality })} aria-label="Rendering quality">
          <option value="cinematic">Cinematic</option>
          <option value="balanced">Balanced</option>
          <option value="light">Light</option>
        </select>
      </label>
    </header>
  );
}

function RequireAuth({ children }: { children: React.ReactNode }) {
  useApi();
  return api.signedIn ? <>{children}</> : <Navigate to="/signin" replace />;
}

export default function App() {
  const { ready, scene, shot } = useStage();
  const { cut } = useDirector();
  useEffect(() => { api.probe(); }, []);
  const veil = scene === "world" ? "world" : `studio-${SHOTS[shot].side}`;

  return (
    <>
      <Stage />
      <div className={`veil ${veil}`} />
      <div className={`letterbox ${cut ? "cut" : scene === "studio" ? "wide" : ""}`} />
      <div className={`curtain ${ready ? "gone" : ""}`} role="status" aria-live="polite">
        <svg viewBox="0 0 92 40" aria-hidden="true"><path d="M2 22h22l6-14 10 26 8-18 6 6h36" /></svg>
        <span className="sr-only">Loading the scene</span>
      </div>
      <TopBar />
      <main>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/signin" element={<SignIn />} />
          <Route path="/app" element={<RequireAuth><Shell /></RequireAuth>}>
            <Route index element={<Overview />} />
            <Route path="devices" element={<Devices />} />
            <Route path="consent" element={<Consent />} />
            <Route path="sync" element={<Sync />} />
            <Route path="outbox" element={<Outbox />} />
            <Route path="assistant" element={<Assistant />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </>
  );
}
