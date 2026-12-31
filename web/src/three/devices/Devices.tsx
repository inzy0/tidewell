// Six procedural devices, each built from primitives so the whole scene ships with no model files.
// Every part is a <Part>, which gives it the pencil draw-in and the dissolve to real material.
import { useMemo, useRef, useState, type ReactNode } from "react";
import { useFrame, type ThreeElements } from "@react-three/fiber";
import { Select } from "@react-three/postprocessing";
import * as THREE from "three";
import { DeviceRoot, Part } from "../sketch";
import { circleLines, polylines, ribbon, ribbonSketch, ringGeometry, roundedRect, screenGeometry, shapeOutline, turn, withSketch } from "../geometry";
import { materials, screenMaterial } from "./materials";
import { oxiScreen, phoneScreen, watchScreen } from "./screens";

export type DeviceKind = "watch" | "ring" | "strap" | "phone" | "patch" | "oximeter";

export interface DeviceProps extends Omit<ThreeElements["group"], "children"> {
  reveal: { current: number };
  hoverable?: boolean;
  onSelect?: () => void;
  spin?: number;          // idle turntable speed, rad/s
}

const X = new THREE.Vector3(1, 0, 0), Y = new THREE.Vector3(0, 1, 0);

function extruded(shape: THREE.Shape, depth: number, bevel: number) {
  const g = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 6, curveSegments: 20 });
  g.translate(0, 0, -depth / 2);
  g.computeVertexNormals();
  return withSketch(g, shapeOutline(shape, [depth / 2 + bevel, -depth / 2 - bevel, 0], bevel));
}

/** Hover lifts and outlines a device; selection is reported up. */
function Hover({ children, enabled, onSelect }: { children: ReactNode; enabled?: boolean; onSelect?: () => void }) {
  const [hover, setHover] = useState(false);
  const g = useRef<THREE.Group>(null);
  useFrame((_, dt) => {
    if (!g.current) return;
    const target = hover ? 1.06 : 1;
    const s = THREE.MathUtils.damp(g.current.scale.x, target, 8, dt);
    g.current.scale.setScalar(s);
  });
  if (!enabled) return <>{children}</>;
  return (
    <group ref={g}
      onPointerOver={(e) => { e.stopPropagation(); setHover(true); document.body.style.cursor = onSelect ? "pointer" : "grab"; }}
      onPointerOut={() => { setHover(false); document.body.style.cursor = ""; }}
      onClick={(e) => { if (onSelect) { e.stopPropagation(); onSelect(); } }}>
      <Select enabled={hover}>{children}</Select>
    </group>
  );
}

function useSpin(speed = 0) {
  const ref = useRef<THREE.Group>(null);
  useFrame((_, dt) => { if (ref.current && speed) ref.current.rotation.y += speed * dt; });
  return ref;
}

export function Watch({ reveal, hoverable, onSelect, spin, ...group }: DeviceProps) {
  const m = materials();
  const spinRef = useSpin(spin);
  const screen = useMemo(() => {
    const s = watchScreen(() => 61 + Math.sin(performance.now() / 4000) * 3);
    return { live: s, mat: screenMaterial(s.texture) };
  }, []);
  useFrame((st) => screen.live.draw(st.clock.elapsedTime));

  const geo = useMemo(() => {
    const W = 0.92, H = 1.08, D = 0.24, B = 0.06;
    const caseG = extruded(roundedRect(W, H, 0.27), D, B);
    const scr = screenGeometry(W - 0.1, H - 0.1, 0.22);
    const crown = new THREE.CylinderGeometry(0.075, 0.075, 0.11, 32, 1); crown.rotateZ(Math.PI / 2);
    const crownRidge = withSketch(new THREE.CylinderGeometry(0.08, 0.08, 0.05, 24, 1), circleLines([[0.08, 0.025], [0.08, -0.025]])); turn(crownRidge, "z", Math.PI / 2);
    const button = extruded(roundedRect(0.06, 0.26, 0.03), 0.06, 0.012); turn(button, "y", Math.PI / 2);
    const z0 = -0.03, top = H / 2 + 0.02;
    const pts = [
      new THREE.Vector3(0, top - 0.06, z0), new THREE.Vector3(0, top + 0.22, z0 - 0.08), new THREE.Vector3(0, top + 0.42, -0.42),
      new THREE.Vector3(0, top + 0.36, -0.95), new THREE.Vector3(0, 0.18, -1.38), new THREE.Vector3(0, -0.4, -1.32),
      new THREE.Vector3(0, -top - 0.38, -0.88), new THREE.Vector3(0, -top - 0.4, -0.38), new THREE.Vector3(0, -top - 0.2, z0 - 0.08),
      new THREE.Vector3(0, -top + 0.06, z0),
    ];
    const curve = new THREE.CatmullRomCurve3(pts, false, "centripetal");
    const band = withSketch(ribbon(curve, 0.74, 0.07, 140, X), ribbonSketch(curve, 0.74, X, 140, 14));
    const sensor = new THREE.SphereGeometry(0.34, 48, 16, 0, Math.PI * 2, 0, Math.PI * 0.22); sensor.rotateX(-Math.PI / 2); sensor.scale(1, 1, 0.5);
    const leds = new THREE.CircleGeometry(0.025, 16);
    return { caseG, scr, crown, crownRidge, button, band, sensor, leds, D, B, W };
  }, []);

  return (
    <DeviceRoot reveal={reveal} {...group}>
      <group ref={spinRef}>
        <Hover enabled={hoverable} onSelect={onSelect}>
          <Part geometry={geo.caseG} material={m.aluminium} />
          <Part geometry={geo.scr} material={screen.mat} position={[0, 0, geo.D / 2 + geo.B + 0.003]} />
          <Part geometry={geo.crown} material={m.aluminium} position={[geo.W / 2 + 0.08, 0.2, 0]} />
          <Part geometry={geo.crownRidge} material={m.amberGlow} position={[geo.W / 2 + 0.13, 0.2, 0]} />
          <Part geometry={geo.button} material={m.darkAluminium} position={[geo.W / 2 + 0.04, -0.2, 0]} />
          <Part geometry={geo.band} material={m.loop} />
          <Part geometry={geo.sensor} material={m.sensor} position={[0, 0, -geo.D / 2 - geo.B + 0.01]} />
          {[-0.08, 0, 0.08].map((x) => (
            <Part key={x} geometry={geo.leds} material={m.led} shadow={false} position={[x, 0.04, -geo.D / 2 - geo.B - 0.06]} rotation={[0, Math.PI, 0]} />
          ))}
        </Hover>
      </group>
    </DeviceRoot>
  );
}

export function Ring({ reveal, hoverable, onSelect, spin, ...group }: DeviceProps) {
  const m = materials();
  const spinRef = useSpin(spin);
  const geo = useMemo(() => {
    const inner = 0.44, outer = 0.54, h = 0.3;
    const ring = withSketch(ringGeometry(inner, outer, h, 0.45), circleLines([[outer, h / 2 - 0.02], [outer, -h / 2 + 0.02], [inner, h / 2 - 0.02], [inner, -h / 2 + 0.02], [outer + 0.002, 0]]));
    const dome = new THREE.SphereGeometry(0.05, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2);
    dome.rotateZ(Math.PI / 2);
    return { ring, dome, inner };
  }, []);
  return (
    <DeviceRoot reveal={reveal} {...group}>
      <group ref={spinRef}>
        <Hover enabled={hoverable} onSelect={onSelect}>
          <Part geometry={geo.ring} material={m.titanium} />
          {[-0.5, 0, 0.5].map((a) => (
            <Part key={a} geometry={geo.dome} material={a === 0 ? m.led : m.sensor} shadow={false}
              position={[Math.cos(Math.PI + a * 0.6) * (geo.inner + 0.005), 0, Math.sin(Math.PI + a * 0.6) * (geo.inner + 0.005)]} rotation={[0, -(Math.PI + a * 0.6), 0]} scale={[-1, 1, 1]} />
          ))}
        </Hover>
      </group>
    </DeviceRoot>
  );
}

export function Strap({ reveal, hoverable, onSelect, spin, ...group }: DeviceProps) {
  const m = materials();
  const spinRef = useSpin(spin);
  const geo = useMemo(() => {
    const pod = extruded(roundedRect(0.9, 0.44, 0.2), 0.16, 0.05);
    const logo = new THREE.CircleGeometry(0.06, 32);
    // the elastic band arcs around a chest: an open curve in the XZ plane, width along Y
    const L = (s: number) => new THREE.CatmullRomCurve3([
      new THREE.Vector3(s * 0.48, 0, -0.04), new THREE.Vector3(s * 0.9, 0, -0.18), new THREE.Vector3(s * 1.35, 0, -0.55),
      new THREE.Vector3(s * 1.6, 0, -1.1), new THREE.Vector3(s * 1.62, 0, -1.6),
    ]);
    const bandL = withSketch(ribbon(L(-1), 0.34, 0.035, 80, Y), ribbonSketch(L(-1), 0.34, Y, 80, 10));
    const bandR = withSketch(ribbon(L(1), 0.34, 0.035, 80, Y), ribbonSketch(L(1), 0.34, Y, 80, 10));
    const snap = new THREE.CylinderGeometry(0.05, 0.05, 0.06, 24); snap.rotateX(Math.PI / 2);
    return { pod, logo, bandL, bandR, snap };
  }, []);
  return (
    <DeviceRoot reveal={reveal} {...group}>
      <group ref={spinRef}>
        <Hover enabled={hoverable} onSelect={onSelect}>
          <Part geometry={geo.pod} material={m.rubberDark} />
          <Part geometry={geo.logo} material={m.amberGlow} shadow={false} position={[0, 0, 0.135]} />
          <Part geometry={geo.bandL} material={m.loop} />
          <Part geometry={geo.bandR} material={m.loop} />
          {[-0.34, 0.34].map((x) => <Part key={x} geometry={geo.snap} material={m.aluminium} position={[x, 0, -0.14]} />)}
        </Hover>
      </group>
    </DeviceRoot>
  );
}

export function Phone({ reveal, hoverable, onSelect, spin, ...group }: DeviceProps) {
  const m = materials();
  const spinRef = useSpin(spin);
  const screen = useMemo(() => { const s = phoneScreen(); return { live: s, mat: screenMaterial(s.texture) }; }, []);
  useFrame((st) => screen.live.draw(st.clock.elapsedTime));
  const geo = useMemo(() => {
    const W = 1.0, H = 2.05, D = 0.09, B = 0.035;
    const body = extruded(roundedRect(W, H, 0.17), D, B);
    const scr = screenGeometry(W - 0.07, H - 0.07, 0.14);
    const bump = extruded(roundedRect(0.4, 0.4, 0.11), 0.04, 0.015);
    const lens = withSketch(new THREE.CylinderGeometry(0.07, 0.07, 0.03, 32), circleLines([[0.07, 0.015], [0.045, 0.016]])); turn(lens, "x", Math.PI / 2);
    const island = screenGeometry(0.26, 0.07, 0.035);
    return { body, scr, bump, lens, island, D, B, W, H };
  }, []);
  return (
    <DeviceRoot reveal={reveal} {...group}>
      <group ref={spinRef}>
        <Hover enabled={hoverable} onSelect={onSelect}>
          <Part geometry={geo.body} material={m.darkAluminium} />
          <Part geometry={geo.scr} material={screen.mat} position={[0, 0, geo.D / 2 + geo.B + 0.002]} />
          <Part geometry={geo.island} material={m.sensor} shadow={false} position={[0, geo.H / 2 - 0.13, geo.D / 2 + geo.B + 0.004]} />
          <group position={[-0.22, geo.H / 2 - 0.3, -geo.D / 2 - geo.B - 0.02]}>
            <Part geometry={geo.bump} material={m.darkAluminium} />
            {[[-0.09, 0.09], [0.09, 0.09], [-0.09, -0.09]].map(([x, y]) => (
              <Part key={`${x}${y}`} geometry={geo.lens} material={m.sensor} position={[x, y, -0.05]} />
            ))}
          </group>
        </Hover>
      </group>
    </DeviceRoot>
  );
}

export function Patch({ reveal, hoverable, onSelect, spin, ...group }: DeviceProps) {
  const m = materials();
  const spinRef = useSpin(spin);
  const geo = useMemo(() => {
    // a continuous glucose sensor: a low dome on an adhesive fabric disc
    const prof = [new THREE.Vector2(0.001, 0.14), new THREE.Vector2(0.18, 0.135), new THREE.Vector2(0.3, 0.11), new THREE.Vector2(0.38, 0.06), new THREE.Vector2(0.4, 0.0)];
    const body = withSketch(new THREE.LatheGeometry(prof, 72), circleLines([[0.4, 0.002], [0.3, 0.11], [0.12, 0.138]]));
    const tape = withSketch(new THREE.CylinderGeometry(0.62, 0.62, 0.012, 96), circleLines([[0.62, 0.006], [0.58, 0.007]]));
    const dot = new THREE.CircleGeometry(0.035, 24); dot.rotateX(-Math.PI / 2);
    return { body, tape, dot };
  }, []);
  return (
    <DeviceRoot reveal={reveal} {...group}>
      <group ref={spinRef}>
        <Hover enabled={hoverable} onSelect={onSelect}>
          <Part geometry={geo.tape} material={m.fabric} />
          <Part geometry={geo.body} material={m.ceramic} position={[0, 0.006, 0]} />
          <Part geometry={geo.dot} material={m.amberGlow} shadow={false} position={[0, 0.148, 0]} />
        </Hover>
      </group>
    </DeviceRoot>
  );
}

export function Oximeter({ reveal, hoverable, onSelect, spin, ...group }: DeviceProps) {
  const m = materials();
  const spinRef = useSpin(spin);
  const screen = useMemo(() => { const s = oxiScreen(); return { live: s, mat: screenMaterial(s.texture) }; }, []);
  useFrame((st) => screen.live.draw(st.clock.elapsedTime));
  const geo = useMemo(() => {
    // fingertip clip: two shells around a finger channel, hinged at the back
    const shellShape = roundedRect(1.0, 0.62, 0.26);
    const upper = extruded(shellShape, 0.18, 0.06); turn(upper, "x", Math.PI / 2);
    const lower = extruded(shellShape, 0.14, 0.06); turn(lower, "x", Math.PI / 2);
    const scr = screenGeometry(0.46, 0.24, 0.05); scr.rotateX(-Math.PI / 2);
    const hinge = withSketch(new THREE.CylinderGeometry(0.06, 0.06, 0.5, 24), circleLines([[0.06, 0.25], [0.06, -0.25]])); turn(hinge, "x", Math.PI / 2);
    const channel = polylines([[new THREE.Vector3(0, -0.45, 0.16), new THREE.Vector3(0, 0.45, 0.16)], [new THREE.Vector3(0, -0.45, -0.16), new THREE.Vector3(0, 0.45, -0.16)]]);
    const groove = withSketch(new THREE.CylinderGeometry(0.16, 0.16, 0.9, 32, 1, true, 0, Math.PI), channel); turn(groove, "z", Math.PI / 2);
    return { upper, lower, scr, hinge, groove };
  }, []);
  return (
    <DeviceRoot reveal={reveal} {...group}>
      <group ref={spinRef}>
        <Hover enabled={hoverable} onSelect={onSelect}>
          <Part geometry={geo.upper} material={m.ceramic} position={[0, 0.22, 0]} rotation={[0, 0, -0.06]} />
          <Part geometry={geo.lower} material={m.rubberDark} position={[0, -0.12, 0]} />
          <Part geometry={geo.scr} material={screen.mat} position={[0.08, 0.378, 0]} rotation={[0, 0, -0.06]} />
          <Part geometry={geo.hinge} material={m.aluminium} position={[-0.52, 0.06, 0]} />
          <Part geometry={geo.groove} material={m.silicone} position={[0.02, 0.05, 0]} />
        </Hover>
      </group>
    </DeviceRoot>
  );
}

export const DEVICE_COMPONENT: Record<DeviceKind, (p: DeviceProps) => React.JSX.Element> = {
  watch: Watch, ring: Ring, strap: Strap, phone: Phone, patch: Patch, oximeter: Oximeter,
};
