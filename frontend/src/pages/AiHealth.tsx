import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import Sidebar from "../components/Sidebar";
import TimeChart from "../components/TimeChart";
import { errorDetail, fetchAiStats, type AiMetrics, type AiStats } from "../lib/api";

// Chart colors: dark-surface steps, validated against #161b22 (CVD and contrast).
const BLUE = "#338ced";
const ORANGE = "#e76624";
const CRITICAL = "#dc3c3d";

const RANGES = [
  { days: 1, label: "Last 24 hours" },
  { days: 7, label: "Last 7 days" },
  { days: 30, label: "Last 30 days" },
];

const FEATURE_NAMES: Record<string, string> = {
  chat: "Q&A chat",
  learning_path: "Learning path",
  lesson: "Lesson (opened)",
  lesson_prep: "Lesson (background)",
  indexing: "Indexing",
  architecture: "Architecture map",
  drift: "README drift",
  other: "Other",
};

const KIND_NAMES: Record<string, string> = { chat: "Reply", embedding: "Embedding" };

const ERROR_NAMES: Record<string, string> = {
  timeout: "Timed out",
  rate_limited: "Rate limited",
  model_unavailable: "Model unavailable",
  connection: "Couldn't connect",
  server_error: "Provider error (5xx)",
  bad_request: "Request rejected",
  auth: "API key problem",
  other: "Other",
};

const compactFormat = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
const wholeFormat = new Intl.NumberFormat();

function compact(n: number): string {
  return n < 10_000 ? wholeFormat.format(n) : compactFormat.format(n);
}

function ms(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  if (v < 1000) return `${Math.round(v)} ms`;
  if (v < 10_000) return `${(v / 1000).toFixed(1)} s`;
  return `${Math.round(v / 1000)} s`;
}

function msTick(v: number): string {
  return v === 0 ? "0" : ms(v).replace(".0 s", " s");
}

function plural(n: number, one: string, many: string): string {
  return `${compact(n)} ${n === 1 ? one : many}`;
}

function pct(rate: number): string {
  if (rate === 0) return "0%";
  if (rate < 0.001) return "<0.1%";
  return `${(rate * 100).toFixed(rate < 0.1 ? 1 : 0)}%`;
}

function health(rate: number): { level: "good" | "warning" | "critical"; icon: string; label: string } {
  if (rate < 0.02) return { level: "good", icon: "✓", label: "Healthy" };
  if (rate < 0.1) return { level: "warning", icon: "!", label: "Some failures" };
  return { level: "critical", icon: "✕", label: "Failing often" };
}

function StatTile({ label, value, note, children }: { label: string; value: string; note?: string; children?: ReactNode }) {
  return (
    <div className="stat-tile">
      <div className="stat-tile-label">{label}</div>
      <div className="stat-tile-value">{value}</div>
      {note && <div className="stat-tile-note">{note}</div>}
      {children}
    </div>
  );
}

function MetricsCells({ m }: { m: AiMetrics }) {
  return (
    <>
      <td className="num">{wholeFormat.format(m.calls)}</td>
      <td className="num">
        {pct(m.error_rate)}
        {m.errors > 0 && <span className="cell-note"> ({wholeFormat.format(m.errors)})</span>}
      </td>
      <td className="num">{ms(m.p50_ms)}</td>
      <td className="num">{ms(m.p95_ms)}</td>
      <td className="num">{compact(m.tokens_in + m.tokens_out)}</td>
    </>
  );
}

const METRIC_HEADERS = (
  <>
    <th className="num">Requests</th>
    <th className="num">Failed</th>
    <th className="num" title="Median time of successful requests">Typical</th>
    <th className="num" title="95th percentile: 1 in 20 successful requests took longer">Slowest 5%</th>
    <th className="num">Tokens</th>
  </>
);

function AiHealth() {
  const [days, setDays] = useState(7);
  const [data, setData] = useState<AiStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<{ status?: number; message: string } | null>(null);

  const load = useCallback(async (range: number) => {
    setLoading(true);
    try {
      setData(await fetchAiStats(range));
      setError(null);
    } catch (e) {
      const status = (e as { response?: { status?: number } })?.response?.status;
      setError({ status, message: errorDetail(e, "Couldn't load AI health. Is the API running?") });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load(days);
  }, [days, load]);

  const chat = data?.by_kind.find((k) => k.kind === "chat");
  const embedding = data?.by_kind.find((k) => k.kind === "embedding");
  const starts = useMemo(() => (data?.over_time ?? []).map((b) => new Date(b.start)), [data]);
  const bucket = data?.bucket ?? "day";

  const requestSeries = useMemo(
    () => [
      { key: "ok", label: "Succeeded", color: BLUE, values: (data?.over_time ?? []).map((b) => b.calls - b.errors) },
      { key: "failed", label: "Failed", color: CRITICAL, values: (data?.over_time ?? []).map((b) => b.errors) },
    ],
    [data],
  );
  const latencySeries = useMemo(
    () => [
      { key: "p50", label: "Typical", color: BLUE, values: (data?.over_time ?? []).map((b) => b.by_kind.chat?.p50_ms ?? null) },
      { key: "p95", label: "Slowest 5%", color: ORANGE, values: (data?.over_time ?? []).map((b) => b.by_kind.chat?.p95_ms ?? null) },
    ],
    [data],
  );
  const hasChatLatency = latencySeries.some((s) => s.values.some((v) => v !== null));
  const maxErrorCount = Math.max(1, ...(data?.error_types ?? []).map((e) => e.count));

  function renderBody() {
    if (error && !data) {
      if (error.status === 403) {
        return (
          <div className="card">
            <h3>Admins only</h3>
            <p className="muted">
              This page shows how every AI request in the app is doing. To open it, add your sign-in email to{" "}
              <code>ADMIN_EMAILS</code> in <code>backend/.env</code> and restart the API.
            </p>
          </div>
        );
      }
      return (
        <div className="card">
          <p className="error-text">{error.message}</p>
          <button className="btn btn-outline btn-sm" onClick={() => load(days)}>
            Try again
          </button>
        </div>
      );
    }
    if (!data) return <p className="chat-loading">Loading…</p>;
    if (!data.enabled) {
      return (
        <div className="card">
          <h3>AI call logging is off</h3>
          <p className="muted">
            Set <code>MONGODB_URL</code> in <code>backend/.env</code> (for example <code>mongodb://localhost:27017</code>),
            start MongoDB with <code>docker compose up -d mongo</code>, then restart the API and the worker.
          </p>
        </div>
      );
    }
    const s = data.summary!;
    if (s.calls === 0) {
      return (
        <div className="card">
          <h3>No AI requests in this period</h3>
          <p className="muted">Ask a question, open a lesson or index a repo, then come back. Every request shows up here.</p>
        </div>
      );
    }
    const status = health(s.error_rate);

    return (
      <div className={loading ? "ai-health-content is-refreshing" : "ai-health-content"}>
        {error && <p className="error-text">{error.message}</p>}

        <div className="stat-row">
          <StatTile
            label="AI requests"
            value={compact(s.calls)}
            note={`${plural(chat?.calls ?? 0, "reply", "replies")} · ${plural(embedding?.calls ?? 0, "embedding", "embeddings")}`}
          />
          <StatTile label="Failed" value={pct(s.error_rate)} note={`${wholeFormat.format(s.errors)} of ${wholeFormat.format(s.calls)}`}>
            <span className={`health-pill ${status.level}`}>
              <span aria-hidden="true">{status.icon}</span> {status.label}
            </span>
          </StatTile>
          <StatTile label="Typical reply time" value={ms(chat?.p50_ms)} note="Half of AI replies are faster" />
          <StatTile label="Slowest 5% of replies" value={ms(chat?.p95_ms)} note="1 in 20 replies takes longer" />
          <StatTile
            label="Tokens"
            value={compact(s.tokens_in + s.tokens_out)}
            note={`${compact(s.tokens_in)} in · ${compact(s.tokens_out)} out`}
          />
          <StatTile label="Cut-off replies" value={wholeFormat.format(s.truncated)} note="Hit the token limit" />
        </div>

        <div className="ai-health-grid">
          <div className="card">
            <h3>Requests</h3>
            <p className="card-subtitle">Every request to the AI provider, per {bucket}</p>
            <TimeChart
              title="Requests per time period, succeeded and failed"
              kind="stacked"
              starts={starts}
              bucket={bucket}
              series={requestSeries}
              format={(v) => wholeFormat.format(v)}
              integer
            />
          </div>
          <div className="card">
            <h3>Reply time</h3>
            <p className="card-subtitle">How long successful AI replies took, per {bucket} (embeddings excluded)</p>
            {hasChatLatency ? (
              <TimeChart
                title="AI reply time: typical and slowest 5%"
                kind="lines"
                starts={starts}
                bucket={bucket}
                series={latencySeries}
                format={ms}
                formatTick={msTick}
              />
            ) : (
              <p className="chat-loading">No successful replies in this period.</p>
            )}
          </div>
        </div>

        <div className="card">
          <h3>By feature</h3>
          <table className="team-table">
            <thead>
              <tr>
                <th>Feature</th>
                <th>Type</th>
                {METRIC_HEADERS}
              </tr>
            </thead>
            <tbody>
              {data.by_feature.map((f) => (
                <tr key={`${f.feature}:${f.kind}`}>
                  <td>{FEATURE_NAMES[f.feature] ?? f.feature}</td>
                  <td className="muted">{KIND_NAMES[f.kind ?? ""] ?? f.kind}</td>
                  <MetricsCells m={f} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="card">
          <h3>By model</h3>
          <table className="team-table">
            <thead>
              <tr>
                <th>Model</th>
                <th>Type</th>
                {METRIC_HEADERS}
              </tr>
            </thead>
            <tbody>
              {data.by_model.map((m) => (
                <tr key={`${m.model}:${m.kind}`}>
                  <td className="mono">{m.model}</td>
                  <td className="muted">{KIND_NAMES[m.kind ?? ""] ?? m.kind}</td>
                  <MetricsCells m={m} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {data.error_types.length > 0 && (
          <div className="ai-health-grid">
            <div className="card">
              <h3>Why requests failed</h3>
              <ul className="bar-list">
                {data.error_types.map((e) => (
                  <li key={e.error_type}>
                    <span className="bar-list-name">{ERROR_NAMES[e.error_type] ?? e.error_type}</span>
                    <span className="bar-list-track">
                      <span
                        className="bar-list-bar"
                        style={{ width: `${(e.count / maxErrorCount) * 100}%`, background: CRITICAL }}
                        title={`${pct(e.count / s.errors)} of failures`}
                      />
                      <span className="bar-list-value">{wholeFormat.format(e.count)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
            <div className="card">
              <h3>Latest failures</h3>
              <ul className="stat-list">
                {data.recent_errors.map((e, i) => (
                  <li key={i} className="question-item">
                    <span>
                      <strong>{ERROR_NAMES[e.error_type ?? "other"] ?? e.error_type}</strong>
                      {" · "}
                      {FEATURE_NAMES[e.feature ?? "other"] ?? e.feature}
                    </span>
                    <span className="question-meta">
                      {new Date(e.at).toLocaleString()} · <span className="mono">{e.model}</span>
                      {e.latency_ms !== null && ` · after ${ms(e.latency_ms)}`}
                    </span>
                    {e.error && <code className="error-message">{e.error}</code>}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="app-shell">
      <Sidebar />
      <div className="main-panel">
        <div className="main-panel-header">
          <h2>AI health</h2>
        </div>
        <div className="main-panel-body ai-health">
          <p className="muted ai-health-intro">
            Every request CodeSheriff sends to the AI provider is logged in MongoDB: which feature made it, the model, how long it
            took, tokens used, and why it failed. Prompts and answers aren't stored.
          </p>
          <div className="filter-row">
            <div className="range-picker" role="radiogroup" aria-label="Time range">
              {RANGES.map((r) => (
                <button
                  key={r.days}
                  role="radio"
                  aria-checked={days === r.days}
                  className={days === r.days ? "range-option active" : "range-option"}
                  onClick={() => setDays(r.days)}
                >
                  {r.label}
                </button>
              ))}
            </div>
            <button className="btn btn-outline btn-sm" onClick={() => load(days)} disabled={loading}>
              {loading ? "Refreshing…" : "Refresh"}
            </button>
          </div>
          {renderBody()}
        </div>
      </div>
    </div>
  );
}

export default AiHealth;
