// Mutable per-frame state shared between the DOM and the canvas. Values that change every frame
// (scroll, pointer) are plain fields read in useFrame; values that change what is mounted
// (scene, quality, shot) notify subscribers.
import { useSyncExternalStore } from "react";
import { Vector3 } from "three";
import type { DeviceKind } from "./devices/Devices";

export type SceneName = "world" | "studio";
export type Quality = "cinematic" | "balanced" | "light";
export type ShotName = "overview" | "connect" | "intelligence" | "devices" | "consent" | "sync" | "outbox" | "assistant" | "signin";

export interface Shot { device: DeviceKind; cam: [number, number, number]; look: [number, number, number]; side: "left" | "right" | "center" }

// In the studio the featured device sits on a pedestal at the origin. `side` is where the page's
// panel goes; the camera aims past the pedestal toward that side, so the device lands opposite the text.
export const SHOTS: Record<ShotName, Shot> = {
  overview: { device: "watch", cam: [-2.25, 1.4, 5.86], look: [1.35, 0.85, 0], side: "right" },
  connect: { device: "watch", cam: [-2.25, 1.4, 5.86], look: [1.35, 0.85, 0], side: "right" },
  intelligence: { device: "watch", cam: [0.0, 3.2, 11.5], look: [0, 0.9, 0], side: "center" },
  devices: { device: "watch", cam: [0.0, 1.78, 8.78], look: [0, 0.8, 0], side: "right" },
  consent: { device: "ring", cam: [2.59, 1.65, 4.76], look: [-1.55, 0.8, 0], side: "left" },
  sync: { device: "strap", cam: [-2.98, 1.79, 5.37], look: [1.35, 0.75, 0], side: "right" },
  outbox: { device: "patch", cam: [2.95, 2.32, 4.39], look: [-1.2, 0.55, 0], side: "left" },
  assistant: { device: "phone", cam: [2.5, 1.48, 5.86], look: [-1.4, 1.05, 0], side: "left" },
  signin: { device: "watch", cam: [-2.48, 1.39, 5.37], look: [1.3, 0.9, 0], side: "right" },
};

const quality0: Quality = (() => {
  const saved = localStorage.getItem("tidewell.quality") as Quality | null;
  if (saved) return saved;
  const weak = (navigator.hardwareConcurrency ?? 8) <= 4 || matchMedia("(max-width: 700px)").matches;
  return weak ? "light" : "cinematic";
})();

export const stage = {
  scroll: 0,                 // landing page progress 0..1
  pointer: { x: 0, y: 0 },   // -1..1
  heroReveal: { current: 0 },
  featureReveal: { current: 1 }, // the x-ray section: 1 = solid, 0 = drawn as lime lines
  studioReveal: { current: 0 },
  focus: null as DeviceKind | null, // Devices page selection
  focusPoint: new Vector3(0, 0.2, 0), // what the lens is focused on
  reducedMotion: matchMedia("(prefers-reduced-motion: reduce)").matches,
};

type Slow = { scene: SceneName; quality: Quality; shot: ShotName; device: DeviceKind; ready: boolean };
let slow: Slow = { scene: "world", quality: quality0, shot: "overview", device: "watch", ready: false };
const subs = new Set<() => void>();

export function setStage(patch: Partial<Slow>) {
  slow = { ...slow, ...patch };
  if (patch.quality) localStorage.setItem("tidewell.quality", patch.quality);
  subs.forEach((f) => f());
}
export function getStage() { return slow; }
export function useStage() {
  return useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => slow);
}

if (typeof window !== "undefined") {
  window.addEventListener("pointermove", (e) => {
    stage.pointer.x = (e.clientX / innerWidth) * 2 - 1;
    stage.pointer.y = -((e.clientY / innerHeight) * 2 - 1);
  }, { passive: true });
}
