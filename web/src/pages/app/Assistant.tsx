import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";

type Msg = { me: boolean; text: string; src?: string };
const SUGGEST = ["How did I sleep this week?", "What's my resting heart rate?", "Is my HRV going up?", "Which devices are connected?"];
const SRC = { vault: "From your vault", local_llm: "Written by your local model from vault figures", demo: "Demo vault" } as const;

export default function Assistant() {
  const [log, setLog] = useState<Msg[]>([{ me: false, text: "Ask about any reading in your vault: sleep, resting heart rate, HRV, steps, oxygen. Answers come from your own records on this computer." }]);
  const [q, setQ] = useState(""), [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [log, busy]);

  async function ask(text: string) {
    if (!text.trim() || busy) return;
    setLog((l) => [...l, { me: true, text }]); setQ(""); setBusy(true);
    try {
      const r = await api.chat(text);
      setLog((l) => [...l, { me: false, text: r.answer, src: SRC[r.source] + (r.note ? `. ${r.note}` : "") }]);
    } catch (e) {
      setLog((l) => [...l, { me: false, text: e instanceof Error ? `That didn't work: ${e.message}` : "That didn't work. Try again." }]);
    } finally { setBusy(false); }
  }

  return (
    <>
      <header className="page-head enter">
        <h1>Ask your data</h1>
        <p>Plain answers about your own readings. Not medical advice.</p>
      </header>
      <section className="panel chat enter" aria-label="Conversation">
        <div className="chat-log" aria-live="polite">
          {log.map((m, i) => <p key={i} className={`bubble ${m.me ? "me" : ""}`}>{m.text}{m.src && <span className="src">{m.src}</span>}</p>)}
          {busy && <p className="bubble typing" aria-label="Answering"><span /><span /><span /></p>}
          <div ref={end} />
        </div>
        <div>
          <div className="suggest">{SUGGEST.map((s) => <button key={s} onClick={() => ask(s)}>{s}</button>)}</div>
          <form onSubmit={(e) => { e.preventDefault(); ask(q); }}>
            <label htmlFor="q" className="sr-only">Your question</label>
            <input id="q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about your sleep, heart rate, steps" autoComplete="off" />
            <button className="btn" type="submit" disabled={busy || !q.trim()}>Ask</button>
          </form>
        </div>
      </section>
    </>
  );
}
