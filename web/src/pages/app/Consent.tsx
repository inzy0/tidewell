import { api } from "../../api/client";
import type { Metric } from "../../api/types";
import { useAsync } from "../../ui/useAsync";
import { METRIC_LABEL } from "../../ui/metrics";

const STATE_COPY = {
  full: "Collecting everything, sharing everything with research.",
  partial: "Some readings are kept private or not collected.",
  zero: "Nothing is collected. Your vault stays empty.",
};

export default function Consent() {
  const c = useAsync(() => api.consent());
  const set = async (m: Metric, collect: boolean, share: boolean) => c.setData(await api.setConsent(m, collect, share));
  const preset = async (p: "full" | "zero" | "local_only") => c.setData(await api.preset(p));
  const rows = c.data ? (Object.keys(c.data.metrics) as Metric[]) : [];

  return (
    <>
      <header className="page-head enter">
        <h1>What you share</h1>
        <p>Choose, for each kind of reading, whether the vault keeps it and whether research may see it. Turning sharing off later also tells research to delete what it already has.</p>
      </header>

      {c.error && <p className="error">Couldn't load your choices: {c.error}</p>}
      {c.data && (
        <>
          <section className="panel enter" aria-labelledby="now">
            <h2 id="now" className="sr-only">Current setting</h2>
            <p className="consent-state">{c.data.state === "full" ? "Sharing all" : c.data.state === "zero" ? "Collecting nothing" : "Sharing some"}</p>
            <p className="sub">{STATE_COPY[c.data.state]}</p>
            <div className="presets" style={{ marginTop: "1rem" }}>
              <button className="btn small" onClick={() => preset("full")}>Share everything</button>
              <button className="btn quiet small" onClick={() => preset("local_only")}>Keep everything private</button>
              <button className="btn quiet small" onClick={() => preset("zero")}>Collect nothing</button>
            </div>
          </section>

          <section className="panel enter" aria-labelledby="per">
            <h2 id="per">Reading by reading</h2>
            <div className="consent-row consent-head" aria-hidden="true"><span /><span>Keep</span><span>Share</span></div>
            {rows.map((m) => {
              const v = c.data!.metrics[m];
              return (
                <div className="consent-row" key={m}>
                  <span>{METRIC_LABEL[m]}</span>
                  <button className="switch" role="switch" aria-checked={v.collect} aria-label={`Keep ${METRIC_LABEL[m]}`}
                    onClick={() => set(m, !v.collect, v.share && !v.collect)} />
                  <button className="switch share" role="switch" aria-checked={v.share} aria-label={`Share ${METRIC_LABEL[m]} with research`}
                    disabled={!v.collect} title={v.collect ? undefined : "Keep this reading first to share it"}
                    onClick={() => set(m, v.collect, !v.share)} />
                </div>
              );
            })}
          </section>
        </>
      )}
    </>
  );
}
