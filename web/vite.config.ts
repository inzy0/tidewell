import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// VITE_BASE=./ for GitHub Pages or any sub-path; the app uses hash routing so it works anywhere.
export default defineConfig({
  base: (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env.VITE_BASE ?? "/",
  plugins: [react()],
  server: { port: 5173, host: "127.0.0.1" },
  build: {
    target: "es2022",
    chunkSizeWarningLimit: 2500,
    rollupOptions: {
      output: {
        manualChunks: (id) => {
          // the WebGPU path tracer is left to the lazy photo-mode chunk
          if (id.includes("three-gpu-pathtracer") || id.includes("three.webgpu") || id.includes("three-mesh-bvh")) return undefined;
          if (id.includes("postprocessing") || id.includes("n8ao")) return "post";
          if (id.includes("@react-three") || id.includes("node_modules/three")) return "three";
          if (id.includes("gsap")) return "gsap";
        },
      },
    },
  },
});
