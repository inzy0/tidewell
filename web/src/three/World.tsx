// The landing scene: a sunrise sea under an HDRI sky, with the devices hovering over the water.
// Scroll moves one continuous camera past each device; each one sketches itself in as it comes into view.
import { useEffect, useMemo, useRef } from "react";
import { useFrame, useThree } from "@react-three/fiber";
import { Environment, Float, Sparkles } from "@react-three/drei";
import * as THREE from "three";
import { Water } from "three/examples/jsm/objects/Water.js";
import { waterNormals } from "./textures";
import { Phone, Ring, Strap, Watch } from "./devices/Devices";
import { smooth } from "./sketch";
import { stage, type Quality } from "./store";

export const HDRI = `${import.meta.env.BASE_URL}hdri/qwantani_sunset_puresky_2k.hdr`;

// Brightest texel of the HDRI (measured offline from the file) as a direction, and the sky
// rotation that puts that sunrise straight down the camera's path (-Z).
const SUN_TEX = new THREE.Vector3(0.805, 0.106, 0.584).normalize();
export const SKY_ROT_Y = -2.195;
export const SUN_DIR = SUN_TEX.clone().applyAxisAngle(new THREE.Vector3(0, 1, 0), -SKY_ROT_Y).normalize();

// Camera keys. The landing maps scroll onto them through anchors (see Landing), so the camera
// travels while an opaque section covers the canvas and holds still while the sea is showing.
export const WORLD_KEYS: { pos: [number, number, number]; look: [number, number, number] }[] = [
  { pos: [0, 0.7, 8.6], look: [0.05, -0.62, 0] },     // hero: the watch, centred above the wordmark
  { pos: [0.3, 0.9, -3.3], look: [0, 0.15, -8] },       // x-ray: the chest strap, centred between the callouts
  { pos: [0, 0.35, -11], look: [0, 1.1, -40] },        // talk: the horizon behind the panel
];
export const keyT = (i: number) => i / (WORLD_KEYS.length - 1);

function useWater(quality: Quality) {
  const water = useMemo(() => {
    const res = quality === "light" ? 256 : quality === "balanced" ? 512 : 1024;
    const w = new Water(new THREE.PlaneGeometry(4000, 4000), {
      textureWidth: res, textureHeight: res,
      waterNormals: waterNormals(),
      sunDirection: SUN_DIR.clone(),
      sunColor: 0xf4f1ea,
      waterColor: 0x0b0c0d,
      distortionScale: 2.6,
      alpha: 1,
      fog: false,
    });
    w.rotation.x = -Math.PI / 2;
    w.position.y = -1.15;
    (w.material as THREE.ShaderMaterial).uniforms.size.value = 3.2;
    return w;
  }, [quality]);
  useEffect(() => () => { water.geometry.dispose(); (water.material as THREE.Material).dispose(); }, [water]);
  useFrame((_, dt) => { (water.material as THREE.ShaderMaterial).uniforms.time.value += dt * 0.42; });
  return water;
}

/** Reveal driven by how close the scroll is to a section. Scrolling back sketches it out again. */
function useSectionReveal(at: number) {
  const r = useRef(0);
  useFrame(() => { r.current = smooth(at - 0.13, at - 0.015, stage.scroll); });
  return r;
}

function WorldCamera() {
  const { camera } = useThree();
  const t = useRef(0);
  const pos = useMemo(() => new THREE.Vector3(), []), look = useMemo(() => new THREE.Vector3(), []);
  const curLook = useMemo(() => new THREE.Vector3(...WORLD_KEYS[0].look), []);
  useFrame((_, dt) => {
    t.current = stage.reducedMotion ? stage.scroll : THREE.MathUtils.damp(t.current, stage.scroll, 3.2, dt);
    const n = WORLD_KEYS.length - 1, f = Math.min(n - 1e-6, t.current * n), i = Math.floor(f);
    const k = f - i, e = k * k * (3 - 2 * k);
    const a = WORLD_KEYS[i], b = WORLD_KEYS[i + 1];
    pos.set(...a.pos).lerp(new THREE.Vector3(...b.pos), e);
    look.set(...a.look).lerp(new THREE.Vector3(...b.look), e);
    // portrait screens: centre each subject and pull back, so the device sits above the copy
    if ((camera as THREE.PerspectiveCamera).aspect < 0.9) { look.x *= 0.15; look.y -= 0.6 * (1 - Math.min(1, t.current * 2)); pos.z += THREE.MathUtils.lerp(5.5, 2.6, Math.min(1, t.current * 2)); pos.y += 0.4; pos.x *= 0.4; }
    // a slow handheld drift plus a little pointer parallax
    const tt = performance.now() / 1000;
    const drift = stage.reducedMotion ? 0 : 1;
    pos.x += (Math.sin(tt * 0.31) * 0.03 + stage.pointer.x * 0.18) * drift;
    pos.y += (Math.sin(tt * 0.47) * 0.02 + stage.pointer.y * 0.08) * drift;
    camera.position.copy(pos);
    curLook.lerp(look, 1 - Math.exp(-dt * 6));
    camera.lookAt(curLook);
    stage.focusPoint.copy(look);
  });
  return null;
}

export function World({ quality, onSun }: { quality: Quality; onSun: (m: THREE.Mesh | null) => void }) {
  const water = useWater(quality);
  const r3 = useSectionReveal(0.96), r4 = useSectionReveal(0.98);
  const sunPos = useMemo(() => SUN_DIR.clone().multiplyScalar(900), []);
  const light = useRef<THREE.DirectionalLight>(null);
  useEffect(() => { if (light.current) { light.current.target.position.set(0, 0, -6); light.current.target.updateMatrixWorld(); } }, []);
  const floatOn = !stage.reducedMotion;

  return (
    <>
      <Environment files={HDRI} background backgroundRotation={[0, SKY_ROT_Y, 0]} environmentRotation={[0, SKY_ROT_Y, 0]}
        environmentIntensity={0.7} backgroundIntensity={0.42} />
      <WorldCamera />
      <primitive object={water} />
      <mesh ref={onSun} position={sunPos}>
        <sphereGeometry args={[11, 24, 12]} />
        <meshBasicMaterial color={[5, 3.6, 2.2]} toneMapped={false} />
      </mesh>
      <directionalLight ref={light} position={SUN_DIR.clone().multiplyScalar(30).toArray()} intensity={2.6} color="#F6F3EC"
        castShadow={quality !== "light"} shadow-mapSize={[2048, 2048]} shadow-bias={-0.0004} shadow-normalBias={0.02}
        shadow-camera-left={-12} shadow-camera-right={12} shadow-camera-top={12} shadow-camera-bottom={-12} shadow-camera-far={80} />
      <hemisphereLight args={["#d8dadc", "#0b0c0d", 0.35]} />

      <Float enabled={floatOn} speed={1.2} rotationIntensity={0.35} floatIntensity={0.5}>
        <Watch reveal={stage.heroReveal} position={[0, 0.25, 0]} rotation={[0.08, -0.5, 0.02]} scale={0.95} hoverable />
      </Float>
      <Float enabled={floatOn} speed={0.8} rotationIntensity={0.15} floatIntensity={0.3}>
        <Strap reveal={stage.featureReveal} position={[0, 0.3, -8]} rotation={[0.32, 0.42, 0]} scale={1.05} hoverable />
      </Float>
      <Float enabled={floatOn} speed={1.5} rotationIntensity={0.6} floatIntensity={0.6}>
        <Ring reveal={r3} position={[3.3, 1.7, -27]} rotation={[1.1, 0.3, 0.4]} scale={0.8} hoverable spin={0.25} />
      </Float>
      <Float enabled={floatOn} speed={1.0} rotationIntensity={0.35} floatIntensity={0.5}>
        <Phone reveal={r4} position={[-3.4, 1.6, -29]} rotation={[0.05, 0.55, -0.06]} scale={0.62} hoverable />
      </Float>

      {quality !== "light" && (
        <>
          <Sparkles count={quality === "cinematic" ? 260 : 120} scale={[16, 3.2, 26]} position={[0, 0.6, -8]} size={2.6} speed={0.22} opacity={0.75} color="#F1F1F1" noise={0.6} />
          <Sparkles count={90} scale={[10, 2, 20]} position={[0, 0.2, -7]} size={1.6} speed={0.35} opacity={0.6} color="#C9F065" noise={1} />
        </>
      )}
    </>
  );
}
