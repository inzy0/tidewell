// Procedural textures: no image assets to license, and every map tiles seamlessly.
import * as THREE from "three";

function periodicNoise(size: number, octaves: number, seed: number) {
  // Sum of randomly phased periodic sines over a torus: tileable, smooth, cheap.
  const h = new Float32Array(size * size);
  const waves: [number, number, number, number][] = [];
  let s = seed;
  const r = () => ((s = (s * 16807) % 2147483647) / 2147483647);
  for (let o = 0; o < octaves; o++) {
    const freq = 2 ** o;
    for (let k = 0; k < 6; k++) waves.push([Math.round((r() * 2 - 1) * 4 * freq), Math.round((r() * 2 - 1) * 4 * freq), r() * Math.PI * 2, 1 / (o + 1.4) ** 1.6]);
  }
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    let v = 0;
    for (const [fx, fy, ph, a] of waves) v += Math.sin(((fx * x + fy * y) / size) * Math.PI * 2 + ph) * a;
    h[y * size + x] = v;
  }
  let mn = Infinity, mx = -Infinity;
  for (const v of h) { mn = Math.min(mn, v); mx = Math.max(mx, v); }
  for (let i = 0; i < h.length; i++) h[i] = (h[i] - mn) / (mx - mn);
  return h;
}

function heightToNormal(h: Float32Array, size: number, strength: number): THREE.DataTexture {
  const data = new Uint8Array(size * size * 4);
  const at = (x: number, y: number) => h[((y + size) % size) * size + ((x + size) % size)];
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const dx = (at(x + 1, y) - at(x - 1, y)) * strength;
    const dy = (at(x, y + 1) - at(x, y - 1)) * strength;
    const n = new THREE.Vector3(-dx, -dy, 1).normalize();
    const i = (y * size + x) * 4;
    data[i] = (n.x * 0.5 + 0.5) * 255; data[i + 1] = (n.y * 0.5 + 0.5) * 255; data[i + 2] = (n.z * 0.5 + 0.5) * 255; data[i + 3] = 255;
  }
  const t = new THREE.DataTexture(data, size, size, THREE.RGBAFormat);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter;
  t.needsUpdate = true;
  return t;
}

let cache: Record<string, THREE.Texture> = {};

export function waterNormals() {
  return (cache.water ||= heightToNormal(periodicNoise(256, 4, 7), 256, 6));
}

export function knitNormal() {
  if (cache.knit) return cache.knit;
  const size = 128, h = new Float32Array(size * size);
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const u = (x / size) * Math.PI * 2 * 16, v = (y / size) * Math.PI * 2 * 32;
    h[y * size + x] = 0.5 + 0.35 * Math.sin(u) * Math.sin(v * 0.5 + Math.sin(u) * 0.8) + 0.15 * Math.sin(v);
  }
  return (cache.knit = heightToNormal(h, size, 3));
}

export function brushedRoughness(base = 0.3, spread = 0.12) {
  const key = `brushed${base}${spread}`;
  if (cache[key]) return cache[key];
  const c = document.createElement("canvas"); c.width = c.height = 512;
  const g = c.getContext("2d")!;
  const img = g.createImageData(512, 512);
  let s = 11;
  const r = () => ((s = (s * 16807) % 2147483647) / 2147483647);
  const rows = new Float32Array(512).map(() => r());
  for (let y = 0; y < 512; y++) for (let x = 0; x < 512; x++) {
    const streak = rows[y] * 0.7 + r() * 0.3; // long horizontal grain
    const v = Math.max(0, Math.min(1, base + (streak - 0.5) * spread * 2));
    const i = (y * 512 + x) * 4;
    img.data[i] = img.data[i + 1] = img.data[i + 2] = v * 255; img.data[i + 3] = 255;
  }
  g.putImageData(img, 0, 0);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  return (cache[key] = t);
}

export function floorRoughness() {
  if (cache.floor) return cache.floor;
  const size = 256, h = periodicNoise(size, 5, 31);
  const data = new Uint8Array(size * size * 4);
  for (let i = 0; i < size * size; i++) { const v = 90 + h[i] * 140; data[i * 4] = data[i * 4 + 1] = data[i * 4 + 2] = v; data[i * 4 + 3] = 255; }
  const t = new THREE.DataTexture(data, size, size, THREE.RGBAFormat);
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(22, 22); t.needsUpdate = true;
  t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter;
  return (cache.floor = t);
}

export function resetTextureCache() { Object.values(cache).forEach((t) => t.dispose()); cache = {}; }
