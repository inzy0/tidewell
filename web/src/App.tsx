import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useProgress } from "@react-three/drei";
import Stage from "./three/Stage";
import { getStage, setStage, useStage, type Quality, type ShotName, SHOTS } from "./three/store";
import { api } from "./api/client";
import { Icon } from "./ui/icons";
import Landing from "./pages/Landing";
import SignIn from "./pages/SignIn";
import Shell from "./pages/app/Shell";
import Overview from "./pages/app/Overview";
import Devices from "./pages/app/Devices";
import Connect from "./pages/app/Connect";
import Intelligence from "./pages/app/Intelligence";
import Consent from "./pages/app/Consent";
import Sync from "./pages/app/Sync";
import Outbox from "./pages/app/Outbox";
import Assistant from "./pages/app/Assistant";
import RenderShot from "./three/RenderShot";
import Phone from "./pages/Phone";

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
  const [solid, setSolid] = useState(false);
  useApi();
  const inApp = pathname.startsWith("/app");
  useEffect(() => {
    const f = () => setSolid(scrollY > innerHeight * 0.6);
    f(); addEventListener("scroll", f, { passive: true });
    return () => removeEventListener("scroll", f);
  }, [pathname]);
  const jump = (id: string) => (e: React.MouseEvent) => { e.preventDefault(); document.getElementById(id)?.scrollIntoView({ behavior: "smooth" }); };
  return (
    <header className={`topbar ${solid || inApp ? "solid" : ""}`}>
      <Link to="/" className="brand" aria-label="Tidewell home"><Icon.mark />Tidewell</Link>
      {!inApp && pathname === "/" && (
        <nav aria-label="Site">
          <a href="#/" onClick={jump("intro")}>How it works</a>
          <a href="#/" onClick={jump("xray")}>Devices</a>
          <a href="#/" onClick={jump("talk")}>Ask</a>
        </nav>
      )}
      <label className="quality" style={inApp || pathname !== "/" ? { marginLeft: "auto" } : undefined}>
        <span>Rendering</span>
        <select value={quality} onChange={(e) => setStage({ quality: e.target.value as Quality })} aria-label="Rendering quality">
          <option value="cinematic">Cinematic</option>
          <option value="balanced">Balanced</option>
          <option value="light">Light</option>
        </select>
      </label>
      {!inApp && pathname !== "/signin" && <Link className="btn small" to={api.signedIn ? "/app" : "/signin"}>{api.signedIn ? "Open your vault" : "Sign in"}</Link>}
    </header>
  );
}

/** Counts up with what the loaders report, and never goes backwards. */
function Loader({ ready }: { ready: boolean }) {
  const { progress } = useProgress();
  const [shown, setShown] = useState(0);
  const target = ready ? 100 : Math.min(99, progress);
  useEffect(() => {
    let raf = 0;
    const tick = () => {
      setShown((v) => { const n = v + Math.max(0.4, (target - v) * 0.08); return n >= target ? target : n; });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [target]);
  const done = ready && shown >= 100;
  return (
    <div className={`loader ${done ? "gone" : ""}`} role="status" aria-live="polite">
      <span className="tag tl">Tidewell</span><span className="tag tr">Loading the sky</span>
      <span className="pct">{Math.floor(shown)}%</span>
      <span className="tag bl">Your data stays on this computer</span><span className="tag br">Open source</span>
      <span className="node" style={{ left: "33.333%", top: "50%" }} /><span className="node" style={{ left: "66.666%", top: "25%" }} />
      <span className="node" style={{ left: "16.666%", top: "75%" }} /><span className="node" style={{ left: "83.333%", top: "75%" }} />
    </div>
  );
}

function RequireAuth({ children }: { children: React.ReactNode }) {
  useApi();
  return api.signedIn ? <>{children}</> : <Navigate to="/signin" replace />;
}

export default function App() {
  const { pathname } = useLocation();
  if (pathname.startsWith("/render/")) return <Routes><Route path="/render/:kind" element={<RenderShot />} /></Routes>;
  // the phone page skips the 3D stage: it has to open fast on a phone, often on mobile data
  if (pathname === "/phone") return <Phone />;
  return <Site />;
}

function Site() {
  const { ready, scene, shot } = useStage();
  const { cut } = useDirector();
  useEffect(() => { api.probe(); }, []);
  const veil = scene === "world" ? "world" : `studio-${SHOTS[shot].side}`;

  return (
    <>
      <Stage />
      <div className={`veil ${veil}`} />
      <div className={`letterbox ${cut ? "cut" : scene === "studio" ? "wide" : ""}`} />
      <Loader ready={ready} />
      {scene === "world" && <div className="gridlines" aria-hidden="true" />}
      <TopBar />
      <main>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/signin" element={<SignIn />} />
          <Route path="/app" element={<RequireAuth><Shell /></RequireAuth>}>
            <Route index element={<Overview />} />
            <Route path="connect" element={<Connect />} />
            <Route path="intelligence" element={<Intelligence />} />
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
