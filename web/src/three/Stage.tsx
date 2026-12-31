// One persistent WebGL canvas behind every page. Routes only change which set is built (sea or
// studio) and which shot the camera holds, so moving around never reloads the GPU state.
import { Suspense, useState } from "react";
import { Canvas } from "@react-three/fiber";
import { AdaptiveDpr, Preload, SoftShadows } from "@react-three/drei";
import { Selection } from "@react-three/postprocessing";
import * as THREE from "three";
import { World } from "./World";
import { Studio } from "./Studio";
import { Post } from "./fx/Post";
import { setStage, useStage } from "./store";

function Ready() {
  // mounted only once Suspense resolves (HDRI loaded): tells the DOM the stage is ready
  useState(() => { queueMicrotask(() => setStage({ ready: true })); return 0; });
  return null;
}

export default function Stage() {
  const { scene, quality } = useStage();
  const [sun, setSun] = useState<THREE.Mesh | null>(null);
  const dpr: [number, number] = quality === "cinematic" ? [1, 2] : quality === "balanced" ? [1, 1.5] : [0.75, 1];

  return (
    <div className="stage" aria-hidden="true">
      <Canvas
        flat
        shadows
        dpr={dpr}
        camera={{ fov: 30, near: 0.1, far: 3000, position: [0, 0.45, 4.6] }}
        gl={{ antialias: false, powerPreference: "high-performance", stencil: false }}
        onCreated={({ gl }) => { gl.toneMapping = THREE.NoToneMapping; }}
      >
        {quality !== "light" && <SoftShadows size={24} samples={quality === "cinematic" ? 14 : 8} focus={0.7} />}
        <AdaptiveDpr pixelated={false} />
        <Suspense fallback={null}>
          <Selection>
            {scene === "world" ? <World quality={quality} onSun={setSun} /> : <Studio quality={quality} />}
            <Post quality={quality} scene={scene} sun={scene === "world" ? sun : null} />
          </Selection>
          <Ready />
          <Preload all />
        </Suspense>
      </Canvas>
    </div>
  );
}
