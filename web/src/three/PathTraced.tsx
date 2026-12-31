// Photo mode: the chosen device re-rendered by a real path tracer (three-gpu-pathtracer, WebGPU).
// Loaded on demand, so the main site never downloads it unless asked.
import { useEffect, useState } from "react";
import { Canvas, useThree } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import { WebGPURenderer } from "three/webgpu";
import { WebGPUPathTracer, usePathTracer } from "three-gpu-pathtracer/r3f";
import { HDRLoader } from "three/examples/jsm/loaders/HDRLoader.js";
import * as THREE from "three";
import { DEVICE_COMPONENT, type DeviceKind } from "./devices/Devices";
import { RenderModeContext } from "./sketch";
import { HDRI, SKY_ROT_Y } from "./World";

const full = { current: 1 };

function Sky() {
  const scene = useThree((s) => s.scene);
  const tracer = usePathTracer();
  useEffect(() => {
    let alive = true;
    new HDRLoader().load(HDRI, (tex) => {
      if (!alive) return;
      tex.mapping = THREE.EquirectangularReflectionMapping;
      scene.environment = tex;
      scene.background = tex;
      scene.environmentRotation.set(0, SKY_ROT_Y + 1.4, 0);
      scene.backgroundRotation.set(0, SKY_ROT_Y + 1.4, 0);
      scene.backgroundBlurriness = 0.3;
      scene.backgroundIntensity = 0.5;
      tracer?.updateEnvironment();
    });
    return () => { alive = false; };
  }, [scene, tracer]);
  return null;
}

function Sync() {
  // the path tracer does not track scene changes: rebuild once after the device mounts
  const tracer = usePathTracer();
  const scene = useThree((s) => s.scene), camera = useThree((s) => s.camera);
  useEffect(() => {
    if (!tracer) return;
    const t = setTimeout(() => tracer.setScene(scene, camera), 60);
    return () => clearTimeout(t);
  }, [tracer, scene, camera]);
  return null;
}

export default function PathTraced({ kind, onProgress }: { kind: DeviceKind; onProgress: (msg: string) => void }) {
  const D = DEVICE_COMPONENT[kind];
  const [error, setError] = useState<string | null>(null);
  if (error) return <p className="photo-error">{error}</p>;
  return (
    <RenderModeContext.Provider value="trace">
      <Canvas
        camera={{ fov: 30, position: [0, 0.4, 4.2] }}
        dpr={[1, 1.5]}
        gl={async (props) => {
          try {
            const r = new WebGPURenderer(props as ConstructorParameters<typeof WebGPURenderer>[0]);
            r.toneMapping = THREE.AgXToneMapping;
            await r.init();
            return r;
          } catch (e) {
            setError("This browser could not start WebGPU, which photo mode needs.");
            throw e;
          }
        }}
      >
        <WebGPUPathTracer maxBounces={6} maxSamples={512} renderScale={1}
          onProgress={(e) => onProgress(e.stage === "rendering" && e.samples ? `${Math.floor(e.samples.min)} samples` : e.stage === "building" ? "Building scene" : e.stage === "compiling" ? "Preparing the tracer" : e.stage)}
          onComplete={() => onProgress("Finished")}>
          <Sky />
          <Sync />
          <D reveal={full} position={[0, 0, 0]} rotation={[0.05, -0.55, 0]} scale={0.9} />
          <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.9, 0]}>
            <circleGeometry args={[6, 64]} />
            <meshStandardMaterial color="#1A2C34" roughness={0.35} metalness={0.2} />
          </mesh>
          <rectAreaLight position={[-2, 3, 2]} width={3} height={3} intensity={6} color="#FFE1B3" onUpdate={(l) => l.lookAt(0, 0, 0)} />
        </WebGPUPathTracer>
        <OrbitControls enablePan={false} minDistance={2.4} maxDistance={8} target={[0, 0, 0]} />
      </Canvas>
    </RenderModeContext.Provider>
  );
}
