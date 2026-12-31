import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import gsap from "gsap";
import { stage, useStage } from "../three/store";
import { WORLD_KEYS } from "../three/World";
import { smooth, xray as xrayLines } from "../three/sketch";
import { api } from "../api/client";
import { useApi } from "../App";

const R = `${import.meta.env.BASE_URL}renders/`;

const Arrow = () => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M7 17 17 7M8 7h9v9" /></svg>
);
const Down = () => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 5v14M6 13l6 6 6-6" /></svg>
);

const DEVICES = [
  { n: "01", name: "Watch", img: "watch", text: "Heart rate, steps, sleep and workouts, from the phone's health store or the maker's account." },
  { n: "02", name: "Ring", img: "ring", text: "Sleep stages, resting heart rate, HRV and skin temperature, through Open Wearables." },
  { n: "03", name: "Chest strap", img: "strap", text: "Beat-to-beat heart rate straight over Bluetooth, read with the standard heart rate service." },
  { n: "04", name: "Phone", img: "phone", text: "Apple Health and Health Connect, with the 30 days of history Android allows on first connect." },
  { n: "05", name: "Glucose patch", img: "patch", text: "Continuous glucose readings over Bluetooth, or from the export file the sensor's app gives you." },
  { n: "06", name: "Oximeter", img: "oximeter", text: "Blood oxygen and pulse from a fingertip clip, over the Bluetooth pulse oximeter service." },
];

const STEPS = [
  { t: "Make your vault", d: "Pick a login. Tidewell gives you a random subject number and keeps your name in an encrypted vault on this computer." },
  { t: "Connect a device", d: "Choose your phone's health store, a cloud account through Open Wearables, a Bluetooth device, or a file export." },
  { t: "Sync", d: "Readings arrive in one shape with standard units. Duplicates from two devices are set aside, not deleted." },
  { t: "Choose what to share", d: "Every metric has its own switch for collecting and for sharing. Research only sees what you switch on." },
];

const SERVICES = [
  { t: "Encrypted vault", d: "Names, emails and device serials are sealed with AES-256 and never leave this computer.", icon: "M12 3 5 6v5c0 4.5 3 8.5 7 10 4-1.5 7-5.5 7-10V6l-7-3Z" },
  { t: "Consent per metric", d: "Collect heart rate but not location. Share sleep but not glucose. Change it any time.", icon: "M4 7h10M4 17h6M18 4v6M14 14v6M16 7h4M12 17h8" },
  { t: "Revocation checks", d: "When a cloud account withdraws access, the vault notices and stops asking for it.", icon: "M4 12a8 8 0 1 0 3-6.3M4 4v4h4" },
  { t: "Research outbox", d: "See the exact packet before it goes: readings and a subject number, nothing else.", icon: "M4 6h16v12H4zM4 7l8 6 8-6" },
];

const BOX = [
  ["Tidewell vault", "Python, runs locally"],
  ["Phone health bridge", "iOS and Android"],
  ["Open Wearables bridge", "MIT, self-hosted"],
  ["Bluetooth bridge", "Standard GATT services"],
  ["File import", "FIT, TCX, GPX, CSV"],
  ["Consent and outbox", "Per metric"],
];

/** Scroll position -> camera progress. Anchors make the camera travel while opaque sections cover the sea. */
function useCameraScroll() {
  useEffect(() => {
    let anchors: [number, number][] = [];
    const n = WORLD_KEYS.length - 1;
    const measure = () => {
      const get = (id: string) => document.getElementById(id);
      const hero = get("top"), xray = get("xray"), talk = get("talk");
      if (!hero || !xray || !talk) return;
      const h = innerHeight;
      anchors = [
        [0, 0],
        [hero.offsetHeight * 0.55, 0],
        [xray.offsetTop - h * 0.95, 1 / n],
        [xray.offsetTop + xray.offsetHeight - h, 1 / n],
        [talk.offsetTop - h * 0.9, 2 / n],
      ];
      onScroll();
    };
    const onScroll = () => {
      const y = scrollY;
      let t = anchors.length ? anchors[anchors.length - 1][1] : 0;
      for (let i = 0; i < anchors.length - 1; i++) {
        const [y0, t0] = anchors[i], [y1, t1] = anchors[i + 1];
        if (y <= y1) { t = y <= y0 ? t0 : t0 + (t1 - t0) * ((y - y0) / Math.max(1, y1 - y0)); break; }
      }
      stage.scroll = Math.min(1, Math.max(0, t));
      // the x-ray: solid as it arrives, lines through the middle of the section, solid again on the way out
      const xray = document.getElementById("xray");
      if (xray) {
        const p = (y - xray.offsetTop) / Math.max(1, xray.offsetHeight - innerHeight);
        // sketched in as it arrives, then lime lines over the solid strap through the middle of the section
        stage.featureReveal.current = Math.min(1, Math.max(0, (p + 0.7) / 0.75));
        xrayLines.current = smooth(0.12, 0.3, p) * (1 - smooth(0.82, 0.97, p));
        document.querySelectorAll<HTMLElement>(".callout").forEach((c, i) => c.classList.toggle("on", p > 0.22 + i * 0.08 && p < 0.92));
      }
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(document.body);
    addEventListener("scroll", onScroll, { passive: true });
    addEventListener("resize", measure);
    return () => { ro.disconnect(); removeEventListener("scroll", onScroll); removeEventListener("resize", measure); stage.scroll = 0; stage.featureReveal.current = 1; xrayLines.current = 0; };
  }, []);
}

function Steps() {
  const [i, setI] = useState(0);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused || stage.reducedMotion) return;
    const t = setTimeout(() => setI((v) => (v + 1) % STEPS.length), 5000);
    return () => clearTimeout(t);
  }, [i, paused]);
  return (
    <ol className="step-list" onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}>
      {STEPS.map((s, k) => (
        <li key={s.t}>
          <button aria-current={k === i ? "step" : undefined} onClick={() => setI(k)} onFocus={() => setI(k)}>
            <span className="n">[ {String(k + 1).padStart(2, "0")} ]</span>
            <b>{s.t}</b>
            <p>{s.d}</p>
            <span className="step-bar"><i key={`${k}-${i}`} /></span>
          </button>
        </li>
      ))}
    </ol>
  );
}

function Talk() {
  const [q, setQ] = useState("");
  const [answer, setAnswer] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useApi();
  const ask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!q.trim()) return;
    if (!api.signedIn) api.useDemo();
    setBusy(true);
    try { const r = await api.chat(q.trim()); setAnswer(r.answer); }
    catch { setAnswer("The vault didn't answer. Check that Tidewell is running, then ask again."); }
    finally { setBusy(false); }
  };
  return (
    <div className="talk-panel">
      <div>
        <h2>Ask your data.</h2>
        <p className="sub">Questions are answered from the records in your vault, on your computer. {(!api.signedIn || api.token === "demo") && "Until you sign in, the demo vault answers."}</p>
      </div>
      <form className="talk-form" onSubmit={ask}>
        <label htmlFor="talk-q">Your question</label>
        <input id="talk-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="How did I sleep this week?" autoComplete="off" />
        <div className="talk-answer" aria-live="polite">{busy ? <span className="typing" aria-label="Answering"><span /><span /><span /></span> : answer}</div>
        <button className="btn" disabled={busy}>Ask</button>
      </form>
    </div>
  );
}

export default function Landing() {
  const { ready } = useStage();
  const [inView, setIn] = useState(false);
  useApi();
  useCameraScroll();

  // the one orchestrated moment: when the sky has loaded, the watch draws itself in and the wordmark rises
  useEffect(() => {
    if (!ready) return;
    stage.heroReveal.current = 0;
    const tw = gsap.to(stage.heroReveal, { current: 1, duration: stage.reducedMotion ? 0.01 : 3.4, ease: "power2.inOut", delay: 0.5 });
    const t = setTimeout(() => setIn(true), stage.reducedMotion ? 0 : 700);
    return () => { tw.kill(); clearTimeout(t); };
  }, [ready]);

  const enter = api.signedIn ? "/app" : "/signin";
  const go = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: stage.reducedMotion ? "auto" : "smooth" });

  return (
    <div className="landing">
      <section id="top" className={`sec clear hero ${inView ? "in" : ""}`} aria-labelledby="hero-title">
        <div className="wrap">
          <div className="meta">
            <p>Tidewell gathers what your watch, ring, strap and phone record into one vault on your own computer.</p>
            <div className="right tag"><b>Runs on your computer</b><span>Open source, built on Open Wearables</span></div>
          </div>
          <h1 id="hero-title" className="wordmark" aria-label="Tidewell">
            {"Tidewell".split("").map((c, i) => <span key={i} className="ch" aria-hidden="true" style={{ transitionDelay: `${i * 0.05}s` }}>{c}</span>)}
          </h1>
          <div className="hero-row">
            <p className="tagline">Your body's data, kept by you.</p>
            <div className="hero-actions">
              <Link className="btn" to={enter}>Open your vault</Link>
              <Link className="btn quiet" to="/app" onClick={() => api.useDemo()}>Try the demo vault</Link>
            </div>
          </div>
          <button className="round big" onClick={() => go("intro")} aria-label="Scroll to how it works"><Down /></button>
        </div>
      </section>

      <section id="intro" className="sec paper intro" aria-labelledby="intro-title">
        <div className="wrap">
          <div className="sec-head"><span className="tag">[ 01 ] One vault</span><span className="tag">Tidewell</span></div>
          <div className="grid">
            <div>
              <h2 id="intro-title" className="duo">One vault. <span className="mute">Every device you wear.</span></h2>
              <p className="small-print">A heart rate from a strap and one from a ring become the same record, in standard units, with the original kept alongside it. Research only ever sees what you choose to share, under a number that isn't you.</p>
            </div>
            <button className="round grey" onClick={() => go("specs")} aria-label="Scroll to the details"><Arrow /></button>
          </div>
          <div className="stats">
            <div className="stat"><b>3</b><span>ways in: phone, cloud account, Bluetooth or file</span></div>
            <div className="stat"><b>16</b><span>kinds of reading, from heart rate to glucose</span></div>
            <div className="stat"><b>30 days</b><span>of history from Health Connect on first connect</span></div>
            <div className="stat lime"><b>0</b><span>names, emails or serials in anything shared</span></div>
          </div>
        </div>
      </section>

      <section id="specs" className="sec paper specs" aria-labelledby="specs-title">
        <div className="wrap">
          <div className="spec-card">
            <h2 id="specs-title">What one reading holds.</h2>
            <img src={`${R}watch.png`} alt="A graphite smartwatch with a lime heart rate screen" loading="lazy" />
            <div className="spec-table">
              <dl>
                <div><dt>Reading</dt><dd>Heart rate</dd></div>
                <div><dt>Value</dt><dd>58 per minute</dd></div>
                <div><dt>When</dt><dd>06:41, local +01:00</dd></div>
                <div><dt>Came from</dt><dd>Chest strap, Bluetooth</dd></div>
              </dl>
              <dl>
                <div><dt>Confidence</dt><dd>0.95, measured directly</dd></div>
                <div><dt>Original</dt><dd>Kept alongside</dd></div>
                <div><dt>Subject</dt><dd>Random number</dd></div>
                <div><dt>Shared</dt><dd>Only if you switch it on</dd></div>
              </dl>
            </div>
          </div>
        </div>
      </section>

      <section className="sec paper six" aria-labelledby="six-title">
        <div className="wrap">
          <div className="six-head">
            <h2 id="six-title" className="duo">Six devices. <span className="mute">One record.</span></h2>
            <p>Every device reaches the vault by the shortest honest route it has.</p>
          </div>
          <div className="cells">
            {DEVICES.map((d) => (
              <article className="cell" key={d.n}>
                <span className="num" aria-hidden="true">{d.n}</span>
                <img src={`${R}${d.img}.png`} alt="" loading="lazy" />
                <div><h3>{d.name}</h3><p>{d.text}</p></div>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="sec paper" aria-labelledby="banner-title">
        <div className="wrap banner">
          <div className="lime">
            <h3 id="banner-title">Counted twice, kept once.</h3>
            <div>
              <p style={{ maxWidth: "34ch", marginBottom: "1.2rem" }}>When your watch and phone both record the same run, the vault keeps the more direct reading and sets the copy aside.</p>
              <Link className="btn dark" to="/app" onClick={() => api.useDemo()}>Try the demo vault</Link>
            </div>
          </div>
          <div className="shot"><img src={`${R}strap.png`} alt="A graphite chest strap with a lime logo" loading="lazy" /></div>
        </div>
      </section>

      <section id="xray" className="sec clear xray" aria-labelledby="xray-title">
        <div className="pin">
          <div className="wrap">
            <span className="tag label">[ 02 ] Straight from the device</span>
            <div className="callout l" style={{ left: "8%", top: "30%" }}><b>Electrodes</b>Read each beat from the skin, as an R-R interval.</div>
            <div className="callout r" style={{ right: "8%", top: "26%" }}><b>Heart rate service</b>Standard Bluetooth GATT, so no maker's app is needed.</div>
            <div className="callout l" style={{ left: "10%", top: "56%" }}><b>Skin contact</b>Reported with each beat, so a loose strap shows up in the record.</div>
            <div className="callout r" style={{ right: "10%", top: "52%" }}><b>Beat-to-beat timing</b>Filtered for artefacts, then turned into HRV (RMSSD).</div>
            <h2 id="xray-title">Every reading, traced to its source.</h2>
            <p className="hint">Each record keeps which device made it, how it arrived and how direct the measurement was.</p>
          </div>
        </div>
      </section>

      <section className="sec paper box" aria-labelledby="box-title">
        <div className="wrap">
          <div className="sec-head" style={{ padding: "0 0 1.4rem" }}><span className="tag">[ 03 ] What you get</span><span className="tag">Free and open source</span></div>
          <h2 id="box-title" className="duo">Ready in minutes. <span className="mute">Nothing to buy.</span></h2>
          <div className="box-grid">
            <div className="box-img">
              <img src={`${R}kit.png`} alt="The devices Tidewell reads, laid out flat" loading="lazy" />
            </div>
            <div>
              <ol className="box-list">
                {BOX.map(([a, b], i) => (
                  <li key={a}><span>{String(i + 1).padStart(2, "0")}</span><span>{a}</span><span>{b}</span></li>
                ))}
              </ol>
              <div className="box-bar">
                <span>Already run Open Wearables?</span>
                <a href="https://github.com/the-momentum/open-wearables">Connect your server</a>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="sec paper services" aria-labelledby="svc-title">
        <div className="wrap">
          <div className="svc-head">
            <h2 id="svc-title" className="duo">More than storage. <span className="mute">Control.</span></h2>
            <p>Your name stays on this side. Before anything leaves for research it is stripped to readings and a random subject number.</p>
          </div>
          <div className="svc">
            {SERVICES.map((s, i) => (
              <article key={s.t} className={i === 1 ? "dark" : undefined}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={s.icon} /></svg>
                <div><h3>{s.t}</h3><p>{s.d}</p></div>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="sec dark steps" aria-labelledby="steps-title">
        <div className="wrap steps-grid">
          <div>
            <h2 id="steps-title" className="duo">Your vault in 4 steps. <span className="mute">From install to first sync.</span></h2>
            <Steps />
          </div>
          <img src={`${R}phone.png`} alt="A phone showing the Tidewell vault" loading="lazy" />
        </div>
      </section>

      <section id="talk" className="sec clear talk" aria-label="Ask your data">
        <div className="wrap"><Talk /></div>
      </section>

      <footer className="footer">
        <div className="wrap">
          <div className="big" aria-hidden="true">Tidewell</div>
          <div className="row">
            <span>Tidewell runs on your computer.</span>
            <span>Cloud sync through <a href="https://github.com/the-momentum/open-wearables">Open Wearables</a> (MIT).</span>
            <span>Sky: Qwantani Sunset (Pure Sky) by Greg Zaal and Jarod Guest, <a href="https://polyhaven.com/a/qwantani_sunset_puresky">Poly Haven</a> (CC0).</span>
          </div>
        </div>
      </footer>
    </div>
  );
}
