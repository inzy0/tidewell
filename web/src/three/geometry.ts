import * as THREE from "three";

/** A flat band with rounded edges swept along a curve that lies in a plane with normal `side`. */
export function ribbon(curve: THREE.Curve<THREE.Vector3>, width: number, thickness: number, segments = 96,
  side = new THREE.Vector3(1, 0, 0)): THREE.BufferGeometry {
  // cross-section: a stadium (rounded rectangle) of `width` x `thickness`
  const prof: [number, number][] = [];
  const r = thickness / 2, half = width / 2 - r, steps = 6;
  for (let i = 0; i <= steps; i++) { const a = -Math.PI / 2 + (i / steps) * Math.PI; prof.push([half + Math.cos(a) * r, Math.sin(a) * r]); }
  for (let i = 0; i <= steps; i++) { const a = Math.PI / 2 + (i / steps) * Math.PI; prof.push([-half + Math.cos(a) * r, Math.sin(a) * r]); }
  const P = prof.length;
  const pos: number[] = [], nor: number[] = [], uv: number[] = [], idx: number[] = [];
  const T = new THREE.Vector3(), N = new THREE.Vector3(), S = side.clone().normalize();
  for (let i = 0; i <= segments; i++) {
    const t = i / segments;
    const p = curve.getPointAt(t);
    curve.getTangentAt(t, T);
    N.crossVectors(T, S).normalize();
    for (let j = 0; j < P; j++) {
      const [a, b] = prof[j];
      pos.push(p.x + S.x * a + N.x * b, p.y + S.y * a + N.y * b, p.z + S.z * a + N.z * b);
      // approximate normal from the profile direction
      const [pa, pb] = prof[(j + 1) % P], [qa, qb] = prof[(j - 1 + P) % P];
      const ta = pa - qa, tb = pb - qb;
      const na = tb, nb = -ta; const l = Math.hypot(na, nb) || 1;
      nor.push((S.x * na + N.x * nb) / l, (S.y * na + N.y * nb) / l, (S.z * na + N.z * nb) / l);
      uv.push(j / (P - 1), t * curve.getLength() / width);
    }
  }
  for (let i = 0; i < segments; i++) for (let j = 0; j < P - 1; j++) {
    const a = i * P + j, b = (i + 1) * P + j;
    idx.push(a, b, a + 1, b, b + 1, a + 1);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("normal", new THREE.Float32BufferAttribute(nor, 3));
  g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  g.setIndex(idx);
  return g;
}

export function roundedRect(w: number, h: number, r: number): THREE.Shape {
  const s = new THREE.Shape();
  const x = -w / 2, y = -h / 2;
  s.moveTo(x + r, y);
  s.lineTo(x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r);
  s.lineTo(x + w, y + h - r); s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  s.lineTo(x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r);
  s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y);
  return s;
}

/** Shape geometry with UVs normalised to 0..1 over its bounding box (for screens). */
export function screenGeometry(w: number, h: number, r: number) {
  const g = new THREE.ShapeGeometry(roundedRect(w, h, r), 12);
  const p = g.attributes.position as THREE.BufferAttribute;
  const uv = new Float32Array(p.count * 2);
  for (let i = 0; i < p.count; i++) { uv[i * 2] = p.getX(i) / w + 0.5; uv[i * 2 + 1] = p.getY(i) / h + 0.5; }
  g.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
  return g;
}

/** A flat-sided ring from a lathe of a rounded profile. */
export function ringGeometry(inner: number, outer: number, height: number, round = 0.35) {
  const pts: THREE.Vector2[] = [];
  const w = outer - inner, rr = Math.min(w, height) * round;
  const corners: [number, number, number][] = [
    [outer - rr, height / 2 - rr, 0], [inner + rr, height / 2 - rr, Math.PI / 2],
    [inner + rr, -height / 2 + rr, Math.PI], [outer - rr, -height / 2 + rr, Math.PI * 1.5],
  ];
  for (const [cx, cy, a0] of corners) for (let i = 0; i <= 6; i++) {
    const a = a0 + (i / 6) * (Math.PI / 2);
    pts.push(new THREE.Vector2(cx + Math.cos(a) * rr, cy + Math.sin(a) * rr));
  }
  pts.push(pts[0].clone());
  return new THREE.LatheGeometry(pts, 96);
}

// ---- sketch lines -----------------------------------------------------------
// Smooth surfaces have no hard edges for EdgesGeometry to find, so each shape also carries the
// lines an illustrator would draw: silhouettes, rims and a few contour strokes.

export function polylines(lines: THREE.Vector3[][], closed = false): THREE.BufferGeometry {
  const pos: number[] = [];
  for (const pts of lines) {
    const n = closed ? pts.length : pts.length - 1;
    for (let i = 0; i < n; i++) {
      const a = pts[i], b = pts[(i + 1) % pts.length];
      pos.push(a.x, a.y, a.z, b.x, b.y, b.z);
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  return g;
}

export function withSketch<T extends THREE.BufferGeometry>(geo: T, sketch: THREE.BufferGeometry): T {
  geo.userData.sketch = sketch;
  return geo;
}

/** Outline of a 2D shape repeated at several depths (z), optionally grown by `grow`. */
export function shapeOutline(shape: THREE.Shape, zs: number[], grow = 0): THREE.BufferGeometry {
  const pts2 = shape.getSpacedPoints(96);
  const lines = zs.map((z) => pts2.map((p) => {
    const l = Math.hypot(p.x, p.y) || 1;
    return new THREE.Vector3(p.x + (p.x / l) * grow, p.y + (p.y / l) * grow, z);
  }));
  return polylines(lines, true);
}

export function circleLines(radii: [number, number][], axis: "y" | "z" = "y", seg = 96): THREE.BufferGeometry {
  const lines = radii.map(([r, h]) => Array.from({ length: seg }, (_, i) => {
    const a = (i / seg) * Math.PI * 2;
    return axis === "y" ? new THREE.Vector3(Math.cos(a) * r, h, Math.sin(a) * r) : new THREE.Vector3(Math.cos(a) * r, Math.sin(a) * r, h);
  }));
  return polylines(lines, true);
}

/** Two edge rails plus cross strokes for a ribbon (bands, straps). */
export function ribbonSketch(curve: THREE.Curve<THREE.Vector3>, width: number, side = new THREE.Vector3(1, 0, 0), segments = 96, every = 12) {
  const S = side.clone().normalize().multiplyScalar(width / 2);
  const left: THREE.Vector3[] = [], right: THREE.Vector3[] = [], cross: THREE.Vector3[][] = [];
  for (let i = 0; i <= segments; i++) {
    const p = curve.getPointAt(i / segments);
    left.push(p.clone().add(S)); right.push(p.clone().sub(S));
    if (i % every === 0) cross.push([p.clone().add(S), p.clone().sub(S)]);
  }
  return polylines([left, right, ...cross]);
}

/** Rotate a geometry together with its sketch lines. */
export function turn<T extends THREE.BufferGeometry>(g: T, axis: "x" | "y" | "z", angle: number): T {
  const m = new THREE.Matrix4();
  if (axis === "x") m.makeRotationX(angle); else if (axis === "y") m.makeRotationY(angle); else m.makeRotationZ(angle);
  g.applyMatrix4(m);
  (g.userData.sketch as THREE.BufferGeometry | undefined)?.applyMatrix4(m);
  return g;
}
