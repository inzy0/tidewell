import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import gsap from "gsap";
import { stage, useStage } from "../three/store";
import { api } from "../api/client";
import { useApi } from "../App";

export default function Landing() {
  const { ready } = useStage();
  const [inView, setIn] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useApi();

  // the one orchestrated moment: when the sky has loaded, the watch draws itself in and the title rises
  useEffect(() => {
    if (!ready) return;
    stage.heroReveal.current = 0;
    const tw = gsap.to(stage.heroReveal, { current: 1, duration: stage.reducedMotion ? 0.01 : 3.4, ease: "power2.inOut", delay: 0.5 });
    const t = setTimeout(() => setIn(true), stage.reducedMotion ? 0 : 900);
    return () => { tw.kill(); clearTimeout(t); };
  }, [ready]);

  useEffect(() => {
    const onScroll = () => {
      const max = document.documentElement.scrollHeight - innerHeight;
      stage.scroll = max > 0 ? Math.min(1, Math.max(0, scrollY / max)) : 0;
    };
    onScroll();
    addEventListener("scroll", onScroll, { passive: true });
    addEventListener("resize", onScroll);
    return () => { removeEventListener("scroll", onScroll); removeEventListener("resize", onScroll); stage.scroll = 0; };
  }, []);

  const enter = api.signedIn ? "/app" : "/signin";

  return (
    <div className="landing" ref={root}>
      <section className={`scene-section hero ${inView ? "in" : ""}`} aria-labelledby="hero-title">
        <div className="copy">
          <h1 id="hero-title">
            <span className="line"><span>Your body's</span></span>
            <span className="line"><span>data, kept</span></span>
            <span className="line"><span>by you.</span></span>
          </h1>
          <p className="lede">Tidewell gathers what your watch, ring, strap and phone record into one vault on your own computer. Research only ever sees what you choose to share, under a number that isn't you.</p>
          <div className="actions">
            <Link className="btn" to={enter}>Open your vault</Link>
            <button className="btn quiet" onClick={() => document.getElementById("ways")?.scrollIntoView({ behavior: "smooth" })}>See how it works</button>
          </div>
        </div>
        <span className="scroll-cue" aria-hidden="true">Scroll</span>
      </section>

      <section className="scene-section" id="ways" aria-labelledby="ways-title">
        <div className="copy">
          <h2 id="ways-title">Three ways in, one place to land.</h2>
          <p className="body">Every device reaches the vault by the shortest honest route it has.</p>
          <ul className="ways">
            <li><div><b>From your phone's health store</b><span>Apple Health and Health Connect, including the 30 days of history Android allows on first connect.</span></div></li>
            <li><div><b>From the device's own account</b><span>Garmin, Oura, WHOOP, Polar, Suunto and more, synced by your own Open Wearables server.</span></div></li>
            <li><div><b>Straight from the device</b><span>Bluetooth heart straps, oximeters, cuffs and glucose sensors, or a FIT, TCX or CSV file you export.</span></div></li>
          </ul>
        </div>
      </section>

      <section className="scene-section right" aria-labelledby="record-title">
        <div className="copy">
          <h2 id="record-title">One shape for every reading.</h2>
          <p className="body">A heart rate from a strap and one from a ring become the same record, in standard units, with the original kept alongside it.</p>
          <div className="record" aria-label="Example record">
            <dl>
              <dt>Reading</dt><dd>Heart rate</dd>
              <dt>Value</dt><dd className="v">58 per minute</dd>
              <dt>When</dt><dd>06:41, local time +01:00</dd>
              <dt>Came from</dt><dd>Chest strap, over Bluetooth</dd>
              <dt>Confidence</dt><dd>0.95, measured directly</dd>
            </dl>
          </div>
        </div>
      </section>

      <section className="scene-section" aria-labelledby="dup-title">
        <div className="copy">
          <h2 id="dup-title">Counted twice, kept once.</h2>
          <p className="body">When your watch and your phone both record the same run, the vault keeps the more direct reading and sets the copy aside. Nothing is deleted, and the choice is the same every time.</p>
        </div>
      </section>

      <section className="scene-section right" aria-labelledby="ask-title">
        <div className="copy">
          <h2 id="ask-title">Ask your own data.</h2>
          <p className="body">Questions are answered from the records in your vault, on your computer.</p>
          <div className="chat-teaser" aria-label="Example conversation">
            <p className="bubble me">How did I sleep this week?</p>
            <p className="bubble">You averaged 7 h 12 m over the last 7 nights, 18 minutes more than the week before. Shortest night: Tuesday, 6 h 04 m.</p>
          </div>
        </div>
      </section>

      <section className="scene-section boundary" id="boundary" aria-labelledby="boundary-title">
        <div className="copy">
          <h2 id="boundary-title">Your name stays on this side.</h2>
          <p className="body">Before anything leaves for research it is stripped to readings and a random subject number. Your name, email and device serials never cross, and you can withdraw a metric at any time.</p>
        </div>
      </section>

      <section className="scene-section cta" aria-labelledby="cta-title">
        <h2 id="cta-title">Start with one device.</h2>
        <div className="row" style={{ justifyContent: "center" }}>
          <Link className="btn" to={enter}>Open your vault</Link>
          <Link className="btn quiet" to="/app" onClick={() => api.useDemo()}>Try the demo vault</Link>
        </div>
      </section>

      <footer className="footer">
        <span>Tidewell runs on your computer.</span>
        <span>Cloud sync through <a href="https://github.com/the-momentum/open-wearables">Open Wearables</a> (MIT).</span>
        <span>Sky: Qwantani Sunset (Pure Sky) by Greg Zaal and Jarod Guest, <a href="https://polyhaven.com/a/qwantani_sunset_puresky">Poly Haven</a> (CC0).</span>
      </footer>
    </div>
  );
}
