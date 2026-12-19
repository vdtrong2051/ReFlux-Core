/**
 * Lightweight bounded SVG charts for OC-06E.2 Traffic Analytics.
 * Explicit axis labels, units, legends, timestamps, and honest unavailable states.
 */

import { fmtVal } from './cc_types';

export interface ChartPoint {
  x: number; // simulation_s
  y: number | null;
}

export function TimeSeriesChart({
  title,
  unit,
  color,
  points,
  xLabel = 'Thời gian mô phỏng (giây)',
  digits = 1,
  height = 175,
}: {
  title: string;
  unit: string;
  color: string;
  points: ChartPoint[];
  xLabel?: string;
  digits?: number;
  height?: number;
}) {
  const valid = points.filter((p): p is { x: number; y: number } => p.y != null && Number.isFinite(p.y));
  const w = 520;
  const padL = 48;
  const padR = 14;
  const padT = 16;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = height - padT - padB;

  if (valid.length === 0) {
    return (
      <div className="cc-card cc-chart-card">
        <div className="cc-chart-head">
          <h3>{title}</h3>
          <span className="muted">{unit}</span>
        </div>
        <div className="cc-chart-empty">Chưa có dữ liệu chuỗi thời gian cho phiên hiện tại.</div>
      </div>
    );
  }

  const xMin = valid[0].x;
  const xMax = Math.max(xMin + 1, valid[valid.length - 1].x);
  const yVals = valid.map((p) => p.y);
  const rawMin = Math.min(...yVals, 0);
  const rawMax = Math.max(...yVals, 1);
  const yMax = rawMax * 1.12;
  const yMin = rawMin < 0 ? rawMin * 1.1 : 0;

  const sx = (x: number) => padL + ((x - xMin) / Math.max(1e-6, xMax - xMin)) * plotW;
  const sy = (y: number) => padT + plotH - ((y - yMin) / Math.max(1e-6, yMax - yMin)) * plotH;

  const lineD = valid.map((p, i) => `${i === 0 ? 'M' : 'L'}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(' ');
  const areaD = `${lineD} L${sx(valid[valid.length - 1].x).toFixed(1)},${(padT + plotH).toFixed(1)} L${sx(valid[0].x).toFixed(1)},${(padT + plotH).toFixed(1)} Z`;
  const last = valid[valid.length - 1];
  const yTicks = [yMin, (yMin + yMax) / 2, yMax];

  return (
    <div className="cc-card cc-chart-card">
      <div className="cc-chart-head">
        <h3>{title}</h3>
        <span className="cc-chart-meta">
          <i className="cc-legend-dot" style={{ background: color }} />
          <strong>{fmtVal(last.y, digits)}</strong> {unit} · <small className="muted">{valid.length} mẫu</small>
        </span>
      </div>
      <svg viewBox={`0 0 ${w} ${height}`} className="cc-svg-chart" role="img" aria-label={`${title} (${unit})`}>
        {yTicks.map((t, i) => (
          <g key={i}>
            <line x1={padL} y1={sy(t)} x2={w - padR} y2={sy(t)} stroke="#E2E8F0" strokeWidth="1" />
            <text x={padL - 6} y={sy(t) + 4} textAnchor="end" fontSize="10.5" fill="#64748B">
              {fmtVal(t, digits)}
            </text>
          </g>
        ))}
        <line x1={padL} y1={padT} x2={padL} y2={padT + plotH} stroke="#CBD5E1" strokeWidth="1" />
        <line x1={padL} y1={padT + plotH} x2={w - padR} y2={padT + plotH} stroke="#CBD5E1" strokeWidth="1" />
        <path d={areaD} fill={color} opacity="0.1" />
        <path d={lineD} fill="none" stroke={color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        <circle cx={sx(last.x)} cy={sy(last.y)} r="3.2" fill={color} stroke="#FFFFFF" strokeWidth="1.2" />
        <text x={padL} y={height - 14} textAnchor="start" fontSize="10.5" fill="#64748B">
          {fmtVal(xMin, 1)} s
        </text>
        <text x={padL + plotW / 2} y={height - 4} textAnchor="middle" fontSize="10.5" fill="#475569">
          {xLabel}
        </text>
        <text x={w - padR} y={height - 14} textAnchor="end" fontSize="10.5" fill="#64748B">
          {fmtVal(xMax, 1)} s
        </text>
      </svg>
    </div>
  );
}

export function HorizontalBars({
  title,
  unit,
  items,
  emptyText = 'Chưa có dữ liệu.',
  color = '#2563EB',
}: {
  title: string;
  unit: string;
  items: Array<{ label: string; value: number; sub?: string }>;
  emptyText?: string;
  color?: string;
}) {
  const maxVal = Math.max(1, ...items.map((x) => x.value));
  return (
    <div className="cc-card">
      <div className="cc-chart-head">
        <h3>{title}</h3>
        <span className="muted">{unit}</span>
      </div>
      {items.length === 0 ? (
        <p className="muted">{emptyText}</p>
      ) : (
        <div className="cc-bars">
          {items.map((it) => (
            <div className="cc-bar-item" key={it.label}>
              <div className="cc-bar-label">
                <span>{it.label}</span>
                <strong>{fmtVal(it.value, 0)}{it.sub ? <small className="muted"> · {it.sub}</small> : null}</strong>
              </div>
              <div className="cc-bar-track">
                <i style={{ width: `${Math.max(2, Math.round((100 * it.value) / maxVal))}%`, background: color }} />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
