// Offline product shots: #/render/<kind>?view=...&reveal=... renders one device (or the whole kit)
// on a transparent canvas, so the light page sections can use real renders of our own models.
import { Suspense, useEffect } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { Canvas, useThree } from "@react-three/fiber";
import { ContactShadows, Environment, Lightformer } from "@react-three/drei";
import * as THREE from "three";
import { DEVICE_COMPONENT, type DeviceKind } from "./devices/Devices";

const VIEWS: Record<string, { cam: [number, number, number]; fov: number }> = {
  hero: { cam: [1.9, 1.0, 4.6], fov: 26 },
  front: { cam: [0, 0.25, 4.2], fov: 26 },
  top: { cam: [0, 7.5, 0.01], fov: 30 },
};
const KIT: [DeviceKind, [number, number, number], [number, number, number], number][] = [
  ["phone", [-1.7, 0.06, 0.2], [-Math.PI / 2, 0, 0.12], 0.62],
  ["watch", [0.1, 0.35, -0.6], [-Math.PI / 2 + 0.25, 0, -0.3], 0.62],
  ["ring", [1.55, 0.17, -1.0], [0, 0, 0], 0.55],
  ["strap", [0.4, 0.1, 1.15], [-Math.PI / 2, 0, 0.05], 0.5],
  ["patch", [1.7, 0.01, 0.35], [0, 0, 0], 0.7],
  ["oximeter", [-0.3, 0.25, 0.55], [0, 0.5, 0], 0.45],
];

function Aim({ view }: { view: string }) {
  const camera = useThree((s) => s.camera);
  useEffect(() => { const v = VIEWS[view] ?? VIEWS.hero; camera.position.set(...v.cam); (camera as THREE.PerspectiveCamera).fov = v.fov; camera.lookAt(0, view === "top" ? 0 : 0.05, 0); camera.updateProjectionMatrix(); }, [camera, view]);
  return null;
}

export default function RenderShot() {
  const { kind = "watch" } = useParams();
  const [q] = useSearchParams();
  const view = q.get("view") ?? (kind === "kit" ? "top" : "hero");
  const reveal = { current: Number(q.get("reveal") ?? 1) };
  const ry = Number(q.get("ry") ?? -0.5);
  useEffect(() => { document.body.style.background = "transparent"; document.documentElement.style.background = "transparent"; }, []);
  const D = kind !== "kit" ? DEVICE_COMPONENT[kind as DeviceKind] : null;
  return (
    <div style={{ position: "fixed", inset: 0 }}>
      <Canvas shadows dpr={2} gl={{ alpha: true, preserveDrawingBuffer: true, antialias: true, toneMapping: THREE.AgXToneMapping }}
        camera={{ fov: 26, position: [1.6, 0.9, 3.6] }} onCreated={({ gl }) => gl.setClearColor(0x000000, 0)}>
        <Aim view={view} />
        <Suspense fallback={null}>
          {/* neutral studio: soft white panels, like a product photography softbox */}
          <Environment resolution={256} environmentIntensity={1}>
            <color attach="background" args={["#2a2b2c"]} />
            <Lightformer form="rect" intensity={3} position={[-4, 4, 3]} scale={[5, 3, 1]} target={[0, 0, 0]} />
            <Lightformer form="rect" intensity={1.6} position={[4, 2, 2]} scale={[3, 4, 1]} target={[0, 0, 0]} />
            <Lightformer form="rect" intensity={1.2} position={[0, 6, -3]} scale={[8, 2, 1]} target={[0, 0, 0]} />
            <Lightformer form="ring" intensity={0.25} color="#C9F065" position={[3, -1, -4]} scale={2} target={[0, 0, 0]} />
          </Environment>
          <directionalLight position={[-3, 5, 3]} intensity={2.2} castShadow shadow-mapSize={[2048, 2048]} />
          <directionalLight position={[3, 2, -3]} intensity={0.7} color="#E8EAEC" />
          {D ? (
            <D reveal={reveal} rotation={[0.05, ry, 0]} scale={kind === "phone" ? 0.62 : 0.85} />
          ) : (
            KIT.map(([k, p, r, s]) => { const C = DEVICE_COMPONENT[k]; return <C key={k} reveal={reveal} position={p} rotation={r} scale={s} />; })
          )}
          <ContactShadows position={[0, kind === "kit" ? 0 : -0.95, 0]} opacity={0.45} scale={8} blur={2.6} far={3} resolution={1024} color="#121314" />
        </Suspense>
      </Canvas>
    </div>
  );
}
