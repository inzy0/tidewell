// Live canvas screens. They redraw at ~24 fps from a shared clock, so the watch's ECG trace
// and the phone's numbers move without any React re-render.
import * as THREE from "three";

const AMBER = "#E9A23B", FOAM = "#EAF2EF", TEAL = "#7FD1C7";

// A synthetic, clearly decorative PQRST shape (not anyone's real ECG).
function ecg(phase: number) {
  const p = phase % 1;
  const g = (c: number, w: number, a: number) => a * Math.exp(-((p - c) ** 2) / (2 * w * w));
  return g(0.18, 0.025, 0.12) - g(0.36, 0.008, 0.12) + g(0.39, 0.012, 1) - g(0.42, 0.01, 0.25) + g(0.62, 0.045, 0.28);
}

export interface LiveScreen { texture: THREE.CanvasTexture; draw(t: number): void }

export function watchScreen(bpm = () => 62): LiveScreen {
  const W = 360, H = 440;
  const c = document.createElement("canvas"); c.width = W; c.height = H;
  const g = c.getContext("2d")!;
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  let last = -1;
  const trace: number[] = new Array(140).fill(0);
  return {
    texture: tex,
    draw(t) {
      if (t - last < 1 / 24) return;
      last = t;
      const hr = bpm();
      const beat = t * (hr / 60);
      trace.shift(); trace.push(ecg(beat));
      g.fillStyle = "#03080B"; g.fillRect(0, 0, W, H);
      const time = new Date();
      g.fillStyle = FOAM;
      g.font = "600 34px 'Bricolage Grotesque Variable', sans-serif";
      g.fillText(`${String(time.getHours()).padStart(2, "0")}:${String(time.getMinutes()).padStart(2, "0")}`, 34, 70);
      g.font = "500 22px 'Atkinson Hyperlegible Next Variable', sans-serif";
      g.fillStyle = "rgba(234,242,239,0.55)";
      g.fillText("Heart rate", 34, 158);
      g.fillStyle = AMBER;
      g.font = "700 108px 'Bricolage Grotesque Variable', sans-serif";
      g.fillText(String(Math.round(hr)), 30, 260);
      const numW = g.measureText(String(Math.round(hr))).width;
      g.font = "500 24px 'Atkinson Hyperlegible Next Variable', sans-serif";
      g.fillText("bpm", 30 + numW + 12, 258);
      // ECG trace
      g.strokeStyle = AMBER; g.lineWidth = 4; g.lineJoin = "round"; g.shadowColor = AMBER; g.shadowBlur = 14;
      g.beginPath();
      trace.forEach((v, i) => { const x = 20 + (i / (trace.length - 1)) * (W - 40); const y = 360 - v * 70; i ? g.lineTo(x, y) : g.moveTo(x, y); });
      g.stroke(); g.shadowBlur = 0;
      // pulse dot
      const pulse = Math.max(0, 1 - ((beat % 1) / 0.25));
      g.fillStyle = `rgba(233,162,59,${0.35 + pulse * 0.65})`;
      g.beginPath(); g.arc(W - 46, 60, 9 + pulse * 5, 0, Math.PI * 2); g.fill();
      tex.needsUpdate = true;
    },
  };
}

export function phoneScreen(): LiveScreen {
  const W = 400, H = 820;
  const c = document.createElement("canvas"); c.width = W; c.height = H;
  const g = c.getContext("2d")!;
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  let last = -1;
  return {
    texture: tex,
    draw(t) {
      if (t - last < 1 / 12) return;
      last = t;
      const grd = g.createLinearGradient(0, 0, 0, H);
      grd.addColorStop(0, "#0E1A22"); grd.addColorStop(1, "#16303A");
      g.fillStyle = grd; g.fillRect(0, 0, W, H);
      g.fillStyle = FOAM; g.font = "650 40px 'Bricolage Grotesque Variable', sans-serif";
      g.fillText("Today", 34, 120);
      g.font = "500 22px 'Atkinson Hyperlegible Next Variable', sans-serif";
      g.fillStyle = "rgba(234,242,239,0.6)";
      g.fillText("Kept in your vault", 34, 156);
      const rows: [string, string, string][] = [["Sleep", "7h 18m", TEAL], ["Resting heart rate", "54", AMBER], ["Steps", "8,412", FOAM]];
      rows.forEach(([k, v, col], i) => {
        const y = 230 + i * 150;
        g.fillStyle = "rgba(234,242,239,0.06)";
        g.beginPath(); g.roundRect(24, y - 40, W - 48, 124, 22); g.fill();
        g.fillStyle = "rgba(234,242,239,0.6)"; g.font = "500 22px 'Atkinson Hyperlegible Next Variable', sans-serif";
        g.fillText(k, 48, y);
        g.fillStyle = col; g.font = "700 48px 'Bricolage Grotesque Variable', sans-serif";
        g.fillText(v, 48, y + 58);
        // tiny bars
        for (let b = 0; b < 7; b++) {
          const h = 14 + 34 * (0.5 + 0.5 * Math.sin(b * 1.7 + i * 2 + t * 0.4));
          g.fillStyle = col; g.globalAlpha = b === 6 ? 1 : 0.35;
          g.fillRect(W - 190 + b * 20, y + 64 - h, 12, h);
          g.globalAlpha = 1;
        }
      });
      g.fillStyle = TEAL; g.globalAlpha = 0.9;
      g.beginPath(); g.roundRect(24, H - 130, W - 48, 76, 38); g.fill(); g.globalAlpha = 1;
      g.fillStyle = "#0E1A22"; g.font = "650 26px 'Atkinson Hyperlegible Next Variable', sans-serif";
      g.fillText("Ask your data", 124, H - 82);
      tex.needsUpdate = true;
    },
  };
}

export function oxiScreen(): LiveScreen {
  const W = 256, H = 128;
  const c = document.createElement("canvas"); c.width = W; c.height = H;
  const g = c.getContext("2d")!;
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  let last = -1;
  return {
    texture: tex,
    draw(t) {
      if (t - last < 1 / 12) return;
      last = t;
      g.fillStyle = "#02060A"; g.fillRect(0, 0, W, H);
      g.fillStyle = TEAL; g.font = "700 64px 'Bricolage Grotesque Variable', sans-serif";
      g.fillText("98", 18, 82);
      g.font = "500 20px 'Atkinson Hyperlegible Next Variable', sans-serif"; g.fillText("%", 96, 80);
      g.fillStyle = AMBER; g.font = "700 40px 'Bricolage Grotesque Variable', sans-serif";
      g.fillText(String(60 + Math.round(Math.sin(t * 0.3) * 2)), 150, 78);
      const p = (t * 1.05) % 1;
      g.fillStyle = AMBER;
      for (let i = 0; i < 5; i++) g.globalAlpha = i / 5 < 1 - p ? 1 : 0.2, g.fillRect(150 + i * 16, 96, 10, 12);
      g.globalAlpha = 1;
      tex.needsUpdate = true;
    },
  };
}
