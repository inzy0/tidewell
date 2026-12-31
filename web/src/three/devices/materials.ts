import * as THREE from "three";
import { brushedRoughness, knitNormal } from "../textures";

let M: ReturnType<typeof build> | null = null;

function build() {
  const brushed = brushedRoughness(0.32, 0.1);
  return {
    aluminium: new THREE.MeshPhysicalMaterial({ color: "#C4C6C8", metalness: 1, roughness: 0.34, roughnessMap: brushed, clearcoat: 0.3, clearcoatRoughness: 0.2 }),
    darkAluminium: new THREE.MeshPhysicalMaterial({ color: "#2B3439", metalness: 1, roughness: 0.38, roughnessMap: brushed, clearcoat: 0.4, clearcoatRoughness: 0.18 }),
    titanium: new THREE.MeshPhysicalMaterial({ color: "#B7AE9E", metalness: 1, roughness: 0.22, clearcoat: 0.6, clearcoatRoughness: 0.08 }),
    gold: new THREE.MeshPhysicalMaterial({ color: "#E3B77A", metalness: 1, roughness: 0.18 }),
    glass: new THREE.MeshPhysicalMaterial({ color: "#000000", metalness: 0, roughness: 0.04, clearcoat: 1, clearcoatRoughness: 0.02, emissive: "#ffffff", emissiveIntensity: 1.25 }),
    loop: new THREE.MeshPhysicalMaterial({ color: "#1C1D1F", roughness: 0.86, normalMap: knitNormal(), normalScale: new THREE.Vector2(0.9, 0.9), sheen: 0.5, sheenColor: new THREE.Color("#8A8C8E"), sheenRoughness: 0.6, side: THREE.DoubleSide }),
    silicone: new THREE.MeshPhysicalMaterial({ color: "#D9DFDC", roughness: 0.55, sheen: 0.6, sheenColor: new THREE.Color("#ffffff"), sheenRoughness: 0.6 }),
    rubberDark: new THREE.MeshPhysicalMaterial({ color: "#141516", roughness: 0.62, sheen: 0.4, sheenColor: new THREE.Color("#9A9C9E"), sheenRoughness: 0.8 }),
    ceramic: new THREE.MeshPhysicalMaterial({ color: "#B9C2C0", roughness: 0.38, clearcoat: 1, clearcoatRoughness: 0.12 }),
    sensor: new THREE.MeshPhysicalMaterial({ color: "#0A0F12", roughness: 0.1, clearcoat: 1, emissive: "#3DFF9A", emissiveIntensity: 0.0 }),
    led: new THREE.MeshPhysicalMaterial({ color: "#000000", emissive: "#C9F065", emissiveIntensity: 3 }),
    fabric: new THREE.MeshPhysicalMaterial({ color: "#F3EEE6", roughness: 0.95, sheen: 1, sheenColor: new THREE.Color("#ffffff"), sheenRoughness: 0.9 }),
    amberGlow: new THREE.MeshPhysicalMaterial({ color: "#000000", emissive: "#C9F065", emissiveIntensity: 2.2 }),
  };
}

export function materials() { return (M ||= build()); }

export function screenMaterial(map: THREE.Texture) {
  const m = materials().glass.clone();
  m.emissiveMap = map;
  return m;
}
