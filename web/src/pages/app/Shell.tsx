import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import { useApi } from "../../App";
import { Icon } from "../../ui/icons";
import { SHOTS, useStage } from "../../three/store";

const LINKS = [
  { to: "/app/connect", label: "Connect", icon: Icon.connect },
  { to: "/app", end: true, label: "Overview", icon: Icon.overview },
  { to: "/app/intelligence", label: "Intelligence v2", icon: Icon.intel },
  { to: "/app/devices", label: "Devices", icon: Icon.devices },
  { to: "/app/consent", label: "Sharing", icon: Icon.consent },
  { to: "/app/sync", label: "Sync", icon: Icon.sync },
  { to: "/app/outbox", label: "What leaves", icon: Icon.outbox },
  { to: "/app/assistant", label: "Ask", icon: Icon.assistant },
];

export default function Shell() {
  useApi();
  const nav = useNavigate();
  const { shot } = useStage();
  const demo = api.mode === "demo" || api.token === "demo";
  return (
    <div className="shell">
      <nav className="rail" aria-label="Vault">
        {LINKS.map((l) => (
          <NavLink key={l.to} to={l.to} end={l.end} className={({ isActive }) => (isActive ? "active" : "")}>
            <l.icon /><span>{l.label}</span>
          </NavLink>
        ))}
        <div className="who">
          <span className={`mode-pill ${demo ? "demo" : ""}`}>{demo ? "Demo vault" : "Your vault"}</span>
          <p style={{ marginTop: "0.7rem" }}>Research knows you only as</p>
          <code>{api.subject ?? "not signed in"}</code>
          <button className="ghost small" style={{ marginTop: "0.8rem", border: 0, background: "none", cursor: "pointer", paddingLeft: 0 }}
            onClick={() => { api.signOut(); nav("/"); }}>Lock vault</button>
        </div>
      </nav>
      <div className={`page side-${SHOTS[shot].side}`} key={shot}>
        <Outlet />
      </div>
    </div>
  );
}
