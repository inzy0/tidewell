// The app's interior: a dark product studio with a mirror floor, one volumetric key light and a
// pedestal. Each page is a camera "shot". Changing page sketches the device out, cuts, and draws the
// next one in.
import { useEffect, useMemo, useRef, useState } from "react";
import { useFrame, useThree } from "@react-three/fiber";
import { Environment, Float, MeshReflectorMaterial, SpotLight } from "@react-three/drei";
import * as THREE from "three";
import gsap from "gsap";
import { DEVICE_COMPONENT, type DeviceKind } from "./devices/Devices";
import { floorRoughness } from "./textures";
import { HDRI, SKY_ROT_Y } from "./World";
import { SHOTS, setStage, stage, useStage, type Quality } from "./store";

const DEVICE_FIT: Record<DeviceKind, { scale: number; y: number; rot: [number, number, number] }> = {
  watch: { scale: 0.78, y: 1.05, rot: [0.05, -0.55, 0] },
  ring: { scale: 0.95, y: 0.95, rot: [1.15, 0.2, 0.35] },
  strap: { scale: 0.62, y: 0.95, rot: [0.1, -0.5, 0] },
  phone: { scale: 0.56, y: 1.2, rot: [0.02, -0.45, 0] },
  patch: { scale: 1.05, y: 0.85, rot: [0.95, -0.2, 0.1] },
  oximeter: { scale: 0.85, y: 0.9, rot: [0.25, -0.7, 0] },
};
export const GALLERY: DeviceKind[] = ["watch", "ring", "strap", "phone", "patch", "oximeter"];
/** Gallery slot: a shallow arc, 1.75 apart, so pedestals never touch. */
export const slot = (i: number) => { const k = i - (GALLERY.length - 1) / 2; return { x: k * 1.75, z: -Math.abs(k) * 0.55 }; };

function StudioCamera() {
  const { camera } = useThree();
  const { shot, device } = useStage();
  const look = useMemo(() => new THREE.Vector3(...SHOTS[shot].look), []); // eslint-disable-line react-hooks/exhaustive-deps
  const target = useMemo(() => new THREE.Vector3(), []), tl = useMemo(() => new THREE.Vector3(), []);
  useFrame((_, dt) => {
    const s = SHOTS[shot];
    target.set(...s.cam); tl.set(...s.look);
    if (shot === "devices") {
      // gallery: swing toward the chosen device on the arc
      const p = slot(GALLERY.indexOf(device));
      tl.set(p.x + 1.25, 0.75, p.z);
      target.set(p.x - 0.9, 1.55, p.z + 5.4);
    }
    target.x += stage.pointer.x * 0.25; target.y += stage.pointer.y * 0.12;
    const l = stage.reducedMotion ? 30 : 2.4;
    camera.position.x = THREE.MathUtils.damp(camera.position.x, target.x, l, dt);
    camera.position.y = THREE.MathUtils.damp(camera.position.y, target.y, l, dt);
    camera.position.z = THREE.MathUtils.damp(camera.position.z, target.z, l, dt);
    look.lerp(tl, 1 - Math.exp(-dt * l));
    camera.lookAt(look);
    stage.focusPoint.copy(look);
  });
  return null;
}

function Featured({ kind }: { kind: DeviceKind }) {
  // the shown device lags the requested one: sketch out, swap, sketch in
  const [shown, setShown] = useState(kind);
  useEffect(() => {
    if (kind === shown) { gsap.to(stage.studioReveal, { current: 1, duration: stage.reducedMotion ? 0.01 : 1.8, ease: "power2.inOut" }); return; }
    const tw = gsap.to(stage.studioReveal, { current: 0, duration: stage.reducedMotion ? 0.01 : 0.6, ease: "power2.in", onComplete: () => setShown(kind) });
    return () => { tw.kill(); };
  }, [kind, shown]);
  const D = DEVICE_COMPONENT[shown], fit = DEVICE_FIT[shown];
  return (
    <Float enabled={!stage.reducedMotion} speed={1.2} rotationIntensity={0.25} floatIntensity={0.35} floatingRange={[-0.04, 0.06]}>
      <D key={shown} reveal={stage.studioReveal} position={[0, fit.y, 0]} rotation={fit.rot} scale={fit.scale} hoverable spin={0.12} />
    </Float>
  );
}

const galleryReveal = { current: 0 };

function Gallery() {
  const { device } = useStage();
  useEffect(() => {
    galleryReveal.current = 0;
    const tw = gsap.to(galleryReveal, { current: 1, duration: stage.reducedMotion ? 0.01 : 2.2, ease: "power2.inOut", delay: 0.2 });
    return () => { tw.kill(); };
  }, []);
  return (
    <>
      {GALLERY.map((k, i) => {
        const D = DEVICE_COMPONENT[k], fit = DEVICE_FIT[k];
        const { x, z } = slot(i);
        return (
          <group key={k} position={[x, 0, z]}>
            <Pedestal radius={0.62} glow={device === k} />
            <Float enabled={!stage.reducedMotion} speed={1 + i * 0.1} rotationIntensity={0.25} floatIntensity={0.3}>
              <D reveal={galleryReveal} position={[0, fit.y * 0.9, 0]} rotation={fit.rot} scale={fit.scale * 0.72} hoverable spin={0.15}
                onSelect={() => setStage({ device: k })} />
            </Float>
          </group>
        );
      })}
    </>
  );
}

function Pedestal({ radius = 0.95, glow = true }: { radius?: number; glow?: boolean }) {
  const ring = useRef<THREE.MeshBasicMaterial>(null);
  useFrame((_, dt) => { if (ring.current) ring.current.opacity = THREE.MathUtils.damp(ring.current.opacity, glow ? 0.9 : 0.12, 5, dt); });
  return (
    <group>
      <mesh position={[0, 0.16, 0]} castShadow receiveShadow>
        <cylinderGeometry args={[radius, radius * 1.04, 0.32, 96]} />
        <meshPhysicalMaterial color="#161718" roughness={0.42} metalness={0.6} clearcoat={0.6} clearcoatRoughness={0.3} />
      </mesh>
      <mesh position={[0, 0.322, 0]} rotation={[-Math.PI / 2, 0, 0]}>
        <ringGeometry args={[radius * 0.96, radius * 0.985, 128]} />
        <meshBasicMaterial ref={ring} color="#C9F065" transparent opacity={0.12} toneMapped={false} />
      </mesh>
    </group>
  );
}

export function Studio({ quality }: { quality: Quality }) {
  const { shot, device } = useStage();
  const rough = useMemo(() => floorRoughness(), []);
  const key = useRef<THREE.SpotLight>(null);
  const feature = shot === "connect" ? device : SHOTS[shot].device;  // Connect shows the kind being paired
  const res = quality === "cinematic" ? 1024 : quality === "balanced" ? 512 : 256;

  useEffect(() => { if (key.current) { key.current.target.position.set(0, 0.6, 0); key.current.target.updateMatrixWorld(); } }, []);

  return (
    <>
      <StudioCamera />
      <color attach="background" args={["#0E0F10"]} />
      <fog attach="fog" args={["#0E0F10", 9, 26]} />
      <Environment files={HDRI} environmentIntensity={0.38} environmentRotation={[0, SKY_ROT_Y + 1.4, 0]} />
      <ambientLight intensity={0.08} />

      <SpotLight ref={key} position={[-3.2, 6.2, 2.4]} angle={0.42} penumbra={0.75} intensity={140} distance={18} decay={2}
        color="#F4F2EC" castShadow={quality !== "light"} shadow-mapSize={[2048, 2048]} shadow-bias={-0.0002}
        volumetric={quality !== "light"} attenuation={7.5} anglePower={4.5} opacity={0.38} radiusTop={0.12} radiusBottom={2.6} />
      <spotLight position={[3.6, 3.2, -4.4]} angle={0.5} penumbra={1} intensity={40} color="#DDE3D0" distance={16} decay={2} />
      <pointLight position={[0, 0.6, 3]} intensity={0.8} color="#E6EADF" distance={6} />

      <mesh rotation={[-Math.PI / 2, 0, 0]} receiveShadow>
        <planeGeometry args={[60, 60]} />
        <MeshReflectorMaterial resolution={res} blur={[380, 120]} mixBlur={1} mixStrength={2.2} mixContrast={1.1} mirror={0.55}
          roughness={0.9} roughnessMap={rough} metalness={0.55} color="#101112" depthScale={1.1}
          minDepthThreshold={0.35} maxDepthThreshold={1.4} />
      </mesh>

      {shot === "devices" ? <Gallery /> : (
        <>
          <Pedestal />
          <Featured kind={feature} />
        </>
      )}
    </>
  );
}
