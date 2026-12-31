// Sketch-to-render: every device part draws in as pencil lines, then its real material
// dissolves in through world-space noise with a thin amber burn edge. One number drives it.
import { createContext, useContext, useEffect, useMemo, useRef, type ReactNode } from "react";
import { useFrame, type ThreeElements } from "@react-three/fiber";
import * as THREE from "three";

export type RenderMode = "raster" | "trace";
export const RenderModeContext = createContext<RenderMode>("raster");

interface Reveal { value: number }
const RevealContext = createContext<Reveal>({ value: 1 });

/** Lime lines drawn over solid devices (the landing's x-ray section). 0 = off, 1 = full. */
export const xray = { current: 0 };

const clamp01 = (x: number) => Math.min(1, Math.max(0, x));
export const smooth = (a: number, b: number, x: number) => { const t = clamp01((x - a) / (b - a)); return t * t * (3 - 2 * t); };

/** Wrap a device. `reveal` is read each frame (a ref, so scroll can drive it without re-renders). */
export function DeviceRoot({ reveal, children, ...group }: { reveal: { current: number }; children: ReactNode } & ThreeElements["group"]) {
  const uniform = useMemo<Reveal>(() => ({ value: reveal.current }), []); // eslint-disable-line react-hooks/exhaustive-deps
  useFrame(() => { uniform.value = reveal.current; });
  return (
    <RevealContext.Provider value={uniform}>
      <group {...group}>{children}</group>
    </RevealContext.Provider>
  );
}

const NOISE = /* glsl */ `
varying vec3 vRevealPos;
uniform float uReveal;
float h3(vec3 p){ p = fract(p*0.3183099+.1); p*=17.0; return fract(p.x*p.y*p.z*(p.x+p.y+p.z)); }
float vnoise(vec3 x){ vec3 i=floor(x), f=fract(x); f=f*f*(3.0-2.0*f);
  return mix(mix(mix(h3(i),h3(i+vec3(1,0,0)),f.x), mix(h3(i+vec3(0,1,0)),h3(i+vec3(1,1,0)),f.x),f.y),
             mix(mix(h3(i+vec3(0,0,1)),h3(i+vec3(1,0,1)),f.x), mix(h3(i+vec3(0,1,1)),h3(i+vec3(1,1,1)),f.x),f.y), f.z); }
`;

function applyDissolve(mat: THREE.MeshPhysicalMaterial, reveal: Reveal) {
  mat.onBeforeCompile = (shader) => {
    shader.uniforms.uReveal = reveal as unknown as THREE.IUniform;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nvarying vec3 vRevealPos;")
      .replace("#include <worldpos_vertex>", "#include <worldpos_vertex>\nvRevealPos = (modelMatrix * vec4(transformed, 1.0)).xyz;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", "#include <common>\n" + NOISE)
      .replace("#include <clipping_planes_fragment>", `#include <clipping_planes_fragment>
        float solid = clamp((uReveal - 0.35) / 0.6, 0.0, 1.0);
        float n = vnoise(vRevealPos * 9.0) * 0.65 + vnoise(vRevealPos * 23.0) * 0.35;
        float edge = solid * 1.12 - 0.06;
        if (n > edge) discard;
        float burn = 1.0 - smoothstep(0.0, 0.05, edge - n);`)
      .replace("#include <emissivemap_fragment>", `#include <emissivemap_fragment>
        totalEmissiveRadiance += vec3(1.5, 2.2, 0.45) * burn * step(solid, 0.999);`);
  };
  mat.customProgramCacheKey = () => "tidewell-dissolve";
}

export type PartProps = {
  geometry: THREE.BufferGeometry;
  material: THREE.MeshPhysicalMaterial;
  edgeAngle?: number;        // degrees: crease angle above which an edge is drawn
  lineColor?: string;
  shadow?: boolean;
} & Omit<ThreeElements["mesh"], "geometry" | "material">;

export function Part({ geometry, material, edgeAngle = 28, lineColor = "#C9F065", shadow = true, ...mesh }: PartProps) {
  const mode = useContext(RenderModeContext);
  const reveal = useContext(RevealContext);
  const meshRef = useRef<THREE.Mesh>(null);
  const lineMat = useRef<THREE.LineDashedMaterial>(null);

  const mat = useMemo(() => {
    if (mode === "trace") return material;
    const m = material.clone();
    applyDissolve(m, reveal);
    return m;
  }, [material, mode, reveal]);

  const edges = useMemo(() => {
    if (mode === "trace") return null;
    const hard = new THREE.EdgesGeometry(geometry, edgeAngle);
    const drawn = geometry.userData.sketch as THREE.BufferGeometry | undefined;
    let e: THREE.BufferGeometry = hard;
    if (drawn) {
      // merge the illustrator lines with any hard edges, illustrator lines first so they draw first
      const a = drawn.attributes.position.array as Float32Array, b = hard.attributes.position.array as Float32Array;
      const merged = new Float32Array(a.length + b.length); merged.set(a); merged.set(b, a.length);
      e = new THREE.BufferGeometry(); e.setAttribute("position", new THREE.BufferAttribute(merged, 3));
      hard.dispose();
    }
    const line = new THREE.LineSegments(e);
    line.computeLineDistances();
    const d = e.attributes.lineDistance as THREE.BufferAttribute;
    return { geo: e, max: d && d.count ? d.getX(d.count - 1) : 1 };
  }, [geometry, edgeAngle, mode]);

  useEffect(() => () => { if (mat !== material) mat.dispose(); edges?.geo.dispose(); }, [mat, material, edges]);

  useFrame(() => {
    if (mode === "trace") return;
    const r = reveal.value;
    const draw = smooth(0, 0.55, r), solid = smooth(0.35, 0.95, r);
    if (lineMat.current && edges) {
      lineMat.current.dashSize = edges.max * draw + 1e-4;
      lineMat.current.gapSize = edges.max * 1.05;
      lineMat.current.opacity = Math.max((1 - solid) * Math.min(1, draw * 3), xray.current * draw);
    }
    if (meshRef.current) {
      meshRef.current.visible = solid > 0.001;
      meshRef.current.castShadow = shadow && solid > 0.98;
    }
  });

  return (
    <group position={mesh.position} rotation={mesh.rotation} scale={mesh.scale}>
      <mesh ref={meshRef} geometry={geometry} material={mat} receiveShadow={shadow} castShadow={shadow}
        onPointerOver={mesh.onPointerOver} onPointerOut={mesh.onPointerOut} onClick={mesh.onClick} />
      {edges && (
        <lineSegments geometry={edges.geo} renderOrder={2}>
          <lineDashedMaterial ref={lineMat} color={lineColor} transparent depthWrite={false} dashSize={0} gapSize={edges.max} opacity={0} toneMapped={false} />
        </lineSegments>
      )}
    </group>
  );
}

/** Shared physical materials for all devices (cloned per part by Part, so dissolve uniforms stay per device). */
export function phys(params: THREE.MeshPhysicalMaterialParameters) {
  return new THREE.MeshPhysicalMaterial(params);
}
