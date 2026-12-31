import { lazy, Suspense, useEffect, useState } from "react";
import type { DeviceKind } from "../three/devices/Devices";

const PathTraced = lazy(() => import("../three/PathTraced"));

export default function PhotoMode({ kind, name, onClose }: { kind: DeviceKind; name: string; onClose: () => void }) {
  const [msg, setMsg] = useState("Loading the path tracer");
  const supported = typeof navigator !== "undefined" && "gpu" in navigator;
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    addEventListener("keydown", k); document.body.style.overflow = "hidden";
    return () => { removeEventListener("keydown", k); document.body.style.overflow = ""; };
  }, [onClose]);
  return (
    <div className="photo" role="dialog" aria-modal="true" aria-label={`Photo mode: ${name}`}>
      <header>
        <h2 style={{ fontSize: "var(--step-1)" }}>{name}, path traced</h2>
        <p aria-live="polite">{supported ? `${msg}. Drag to turn it; each move restarts the render.` : ""}</p>
        <button className="btn quiet small" style={{ marginLeft: "auto" }} onClick={onClose} autoFocus>Close photo mode</button>
      </header>
      <div className="canvas-wrap">
        {supported ? (
          <Suspense fallback={<p className="photo-error">Loading the path tracer.</p>}>
            <PathTraced kind={kind} onProgress={setMsg} />
          </Suspense>
        ) : (
          <p className="photo-error">Photo mode traces light with WebGPU, which this browser doesn't offer. Recent Chrome and Edge support it.</p>
        )}
      </div>
    </div>
  );
}
