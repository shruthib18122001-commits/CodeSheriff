import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

/**
 * A small SVG time chart: stacked columns or lines over hour/day buckets.
 * Hover (or arrow keys when focused) shows every series at that time; the
 * same numbers are always available in the "View as table" section below.
 */

export interface ChartSeries {
  key: string;
  label: string;
  /** Mark color only: text always uses the text inks. */
  color: string;
  values: (number | null)[];
}

interface Props {
  title: string;
  kind: "stacked" | "lines";
  starts: Date[];
  bucket: "hour" | "day";
  series: ChartSeries[];
  /** Tooltip, table and end-label values. */
  format: (v: number) => string;
  /** Axis ticks; defaults to `format`. */
  formatTick?: (v: number) => string;
  /** Counts: keep axis steps whole. */
  integer?: boolean;
}

const HEIGHT = 220;
const MARGIN = { top: 12, bottom: 26, left: 56 };
const GRID = "#2b313a";
const BASELINE = "#484f58";
const INK_DIM = "#8b949e";
const SURFACE = "#161b22"; // --color-surface: the gap and ring color
const BAR_MAX = 24;
const GAP = 2;
const END_LABEL_SPACE = 76;

export function bucketLabel(d: Date, bucket: "hour" | "day", long = false): string {
  if (bucket === "day") {
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
  }
  const time = d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return long ? `${d.toLocaleDateString(undefined, { month: "short", day: "numeric" })}, ${time}` : time;
}

function niceTicks(max: number, integer: boolean, count = 4): number[] {
  if (!(max > 0)) return [0, 1];
  const raw = max / count;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const f = raw / pow;
  let step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * pow;
  if (integer) step = Math.max(1, Math.ceil(step));
  const ticks: number[] = [];
  for (let i = 0; i * step < max + step; i++) ticks.push(i * step);
  return ticks;
}

/** A column with 4px rounded corners on top and a square base. */
function columnPath(x: number, y: number, w: number, h: number, rounded: boolean): string {
  const r = rounded ? Math.min(4, w / 2, h) : 0;
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}

function TimeChart({ title, kind, starts, bucket, series, format, formatTick = format, integer = false }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  const [active, setActive] = useState<number | null>(null);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(280, Math.floor(entry.contentRect.width))));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const n = starts.length;
  const showEndLabels = kind === "lines";
  const right = showEndLabels ? END_LABEL_SPACE : 12;
  const plotW = Math.max(width - MARGIN.left - right, 40);
  const plotH = HEIGHT - MARGIN.top - MARGIN.bottom;
  const band = plotW / Math.max(n, 1);
  const cx = (i: number) => MARGIN.left + band * (i + 0.5);

  const totals = useMemo(
    () => starts.map((_, i) => series.reduce((sum, s) => sum + (s.values[i] ?? 0), 0)),
    [starts, series],
  );
  const maxValue =
    kind === "stacked"
      ? Math.max(0, ...totals)
      : Math.max(0, ...series.flatMap((s) => s.values.filter((v): v is number => v !== null)));
  const ticks = niceTicks(maxValue, integer);
  const top = ticks[ticks.length - 1];
  const y = (v: number) => MARGIN.top + plotH * (1 - v / top);
  const baseY = y(0);

  const maxLabels = Math.max(2, Math.floor(plotW / 64));
  const labelStep = Math.ceil(n / maxLabels);

  function indexAt(clientX: number, svg: SVGSVGElement): number {
    const box = svg.getBoundingClientRect();
    const i = Math.floor((clientX - box.left - MARGIN.left) / band);
    return Math.min(Math.max(i, 0), n - 1);
  }

  function onPointerMove(e: PointerEvent<SVGSVGElement>) {
    if (n) setActive(indexAt(e.clientX, e.currentTarget));
  }

  function onKeyDown(e: KeyboardEvent<SVGSVGElement>) {
    if (!n) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      const delta = e.key === "ArrowLeft" ? -1 : 1;
      setActive((i) => Math.min(Math.max((i ?? n - 1) + delta, 0), n - 1));
    } else if (e.key === "Escape") {
      setActive(null);
    }
  }

  // Line end labels only when they sit clearly apart; otherwise the legend names them.
  const endPoints = series.map((s) => {
    for (let i = n - 1; i >= 0; i--) {
      const v = s.values[i];
      if (v !== null && v !== undefined) return { i, v };
    }
    return null;
  });
  const endYs = endPoints.filter(Boolean).map((p) => y(p!.v));
  const endLabelsFit = endYs.every((a, k) => endYs.every((b, j) => j === k || Math.abs(a - b) >= 14));

  const tooltipLeft = active === null ? 0 : cx(active) + 14 + 190 > width ? cx(active) - 14 - 190 : cx(active) + 14;

  return (
    <div className="time-chart">
      {series.length >= 2 && (
        <div className="chart-legend">
          {series.map((s) => (
            <span key={s.key} className="chart-legend-item">
              {kind === "stacked" ? (
                <span className="legend-swatch" style={{ background: s.color }} />
              ) : (
                <span className="legend-line" style={{ background: s.color }} />
              )}
              {s.label}
            </span>
          ))}
        </div>
      )}

      <div ref={wrapRef} className="chart-frame">
        <svg
          width={width}
          height={HEIGHT}
          role="img"
          aria-label={`${title}. Use the left and right arrow keys to read each ${bucket}.`}
          tabIndex={0}
          onPointerMove={onPointerMove}
          onPointerLeave={() => setActive(null)}
          onFocus={() => setActive((i) => i ?? (n ? n - 1 : null))}
          onBlur={() => setActive(null)}
          onKeyDown={onKeyDown}
        >
          {/* Grid and y axis */}
          {ticks.map((t) => (
            <g key={t}>
              <line
                x1={MARGIN.left}
                x2={MARGIN.left + plotW}
                y1={y(t)}
                y2={y(t)}
                stroke={t === 0 ? BASELINE : GRID}
                strokeWidth={1}
                shapeRendering="crispEdges"
              />
              <text x={MARGIN.left - 8} y={y(t)} dy="0.32em" textAnchor="end" className="chart-tick">
                {formatTick(t)}
              </text>
            </g>
          ))}

          {/* X axis labels, anchored to the latest bucket */}
          {starts.map((d, i) => {
            if ((n - 1 - i) % labelStep !== 0) return null;
            const x = cx(i);
            const anchor = x - 24 < 0 ? "start" : x + 24 > width ? "end" : "middle";
            return (
              <text key={i} x={x} y={HEIGHT - 8} textAnchor={anchor} className="chart-tick">
                {bucketLabel(d, bucket)}
              </text>
            );
          })}

          {active !== null && kind === "stacked" && (
            <rect x={cx(active) - band / 2} y={MARGIN.top} width={band} height={plotH} fill="rgba(255,255,255,0.04)" />
          )}

          {kind === "stacked" &&
            starts.map((_, i) => {
              const w = Math.max(Math.min(BAR_MAX, band * 0.7), 2);
              const x = cx(i) - w / 2;
              const parts = series
                .map((s) => ({ s, v: s.values[i] ?? 0 }))
                .filter((p) => p.v > 0);
              let bottom = baseY;
              return (
                <g key={i}>
                  {parts.map((p, k) => {
                    const fullH = (p.v / top) * plotH;
                    const gap = k > 0 ? GAP : 0;
                    const h = Math.max(fullH - gap, 1);
                    const yTop = bottom - gap - h;
                    bottom = yTop;
                    return (
                      <path
                        key={p.s.key}
                        d={columnPath(x, yTop, w, h, k === parts.length - 1)}
                        fill={p.s.color}
                        opacity={active === null || active === i ? 1 : 0.55}
                      />
                    );
                  })}
                </g>
              );
            })}

          {kind === "lines" &&
            series.map((s, si) => {
              let d = "";
              const isolated: number[] = [];
              s.values.forEach((v, i) => {
                if (v === null || v === undefined) return;
                const prev = i > 0 ? s.values[i - 1] : null;
                const next = i < n - 1 ? s.values[i + 1] : null;
                d += `${prev === null || prev === undefined ? "M" : "L"}${cx(i)},${y(v)} `;
                if ((prev === null || prev === undefined) && (next === null || next === undefined)) isolated.push(i);
              });
              const end = endPoints[si];
              return (
                <g key={s.key}>
                  <path d={d} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
                  {isolated.map((i) => (
                    <circle key={i} cx={cx(i)} cy={y(s.values[i]!)} r={4} fill={s.color} stroke={SURFACE} strokeWidth={2} />
                  ))}
                  {end && (
                    <>
                      <circle cx={cx(end.i)} cy={y(end.v)} r={4} fill={s.color} stroke={SURFACE} strokeWidth={2} />
                      {endLabelsFit && (
                        <text x={cx(end.i) + 10} y={y(end.v)} dy="0.32em" className="chart-end-label">
                          {s.label}
                        </text>
                      )}
                    </>
                  )}
                </g>
              );
            })}

          {active !== null && kind === "lines" && (
            <g pointerEvents="none">
              <line x1={cx(active)} x2={cx(active)} y1={MARGIN.top} y2={baseY} stroke={INK_DIM} strokeOpacity={0.6} strokeWidth={1} />
              {series.map((s) => {
                const v = s.values[active];
                return v === null || v === undefined ? null : (
                  <circle key={s.key} cx={cx(active)} cy={y(v)} r={4} fill={s.color} stroke={SURFACE} strokeWidth={2} />
                );
              })}
            </g>
          )}
        </svg>

        {active !== null && (
          <div className="chart-tooltip" style={{ left: tooltipLeft, top: MARGIN.top }} role="status">
            <div className="chart-tooltip-title">{bucketLabel(starts[active], bucket, true)}</div>
            {series.map((s) => {
              const v = s.values[active];
              return (
                <div key={s.key} className="chart-tooltip-row">
                  <span className="legend-line" style={{ background: s.color }} />
                  <strong>{v === null || v === undefined ? "—" : format(v)}</strong>
                  <span>{s.label}</span>
                </div>
              );
            })}
            {kind === "stacked" && series.length > 1 && (
              <div className="chart-tooltip-row chart-tooltip-total">
                <span className="legend-line" style={{ background: "transparent" }} />
                <strong>{format(totals[active])}</strong>
                <span>Total</span>
              </div>
            )}
          </div>
        )}
      </div>

      <details className="chart-table">
        <summary>View as table</summary>
        <table className="team-table">
          <thead>
            <tr>
              <th>{bucket === "day" ? "Day (UTC)" : "Hour"}</th>
              {series.map((s) => (
                <th key={s.key} className="num">
                  {s.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {starts.map((d, i) => (
              <tr key={i}>
                <td>{bucketLabel(d, bucket, true)}</td>
                {series.map((s) => {
                  const v = s.values[i];
                  return (
                    <td key={s.key} className="num">
                      {v === null || v === undefined ? "—" : format(v)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}

export default TimeChart;
