/**
 * A small inline SVG time-series chart.
 *
 * Missing values break the line into separate segments and are counted in the
 * caption. They are never interpolated across and never drawn as zero.
 */
import type { Observation } from './types';

const WIDTH = 320;
const HEIGHT = 130;
const PADDING = { top: 10, right: 8, bottom: 20, left: 38 };

export function renderChart(
  observations: Observation[],
  metric: string,
  unit: string,
): string {
  const points = observations
    .map((o) => ({ time: Date.parse(o.timestamp), value: o.value }))
    .filter((p) => Number.isFinite(p.time))
    .sort((a, b) => a.time - b.time);

  const present = points.filter((p): p is { time: number; value: number } => p.value !== null);
  const missing = points.length - present.length;

  if (present.length < 2) {
    return `<p class="muted">Not enough ${metric} data to plot (${present.length} value(s), ${missing} missing).</p>`;
  }

  const times = present.map((p) => p.time);
  const values = present.map((p) => p.value);
  const minTime = Math.min(...times);
  const maxTime = Math.max(...times);
  const minValue = Math.min(...values);
  const maxValue = Math.max(...values);
  const valueSpan = maxValue - minValue || 1;

  const plotWidth = WIDTH - PADDING.left - PADDING.right;
  const plotHeight = HEIGHT - PADDING.top - PADDING.bottom;
  const x = (time: number) => PADDING.left + ((time - minTime) / (maxTime - minTime || 1)) * plotWidth;
  const y = (value: number) => PADDING.top + plotHeight - ((value - minValue) / valueSpan) * plotHeight;

  // Split into runs of consecutive present values so gaps stay visible.
  const segments: string[] = [];
  let run: string[] = [];
  for (const point of points) {
    if (point.value === null) {
      if (run.length > 1) segments.push(run.join(' '));
      run = [];
    } else {
      run.push(`${x(point.time).toFixed(1)},${y(point.value).toFixed(1)}`);
    }
  }
  if (run.length > 1) segments.push(run.join(' '));

  const paths = segments
    .map((points_) => `<polyline points="${points_}" fill="none" stroke="#4aa3df" stroke-width="1.6" />`)
    .join('');

  const format = (value: number) => (Math.abs(value) >= 100 ? value.toFixed(0) : value.toFixed(2));
  const dateLabel = (time: number) => new Date(time).toISOString().slice(0, 7);

  // Read provenance off the data rather than hardcoding it, so the caption
  // stays true when the underlying source changes.
  const statuses = [...new Set(observations.map((o) => o.status).filter(Boolean))];
  const provenance = statuses.length ? ` · ${statuses.join(', ')}` : '';

  return `
    <svg viewBox="0 0 ${WIDTH} ${HEIGHT}" class="chart" role="img"
         aria-label="${metric} over time">
      <line x1="${PADDING.left}" y1="${PADDING.top}" x2="${PADDING.left}"
            y2="${PADDING.top + plotHeight}" stroke="#cbd5e1" />
      <line x1="${PADDING.left}" y1="${PADDING.top + plotHeight}" x2="${WIDTH - PADDING.right}"
            y2="${PADDING.top + plotHeight}" stroke="#cbd5e1" />
      <text x="4" y="${PADDING.top + 4}" class="axis">${format(maxValue)}</text>
      <text x="4" y="${PADDING.top + plotHeight}" class="axis">${format(minValue)}</text>
      <text x="${PADDING.left}" y="${HEIGHT - 6}" class="axis">${dateLabel(minTime)}</text>
      <text x="${WIDTH - PADDING.right}" y="${HEIGHT - 6}" class="axis" text-anchor="end">${dateLabel(maxTime)}</text>
      ${paths}
    </svg>
    <p class="chart-caption muted">
      ${metric} (${unit}) · ${present.length} values${missing > 0 ? ` · ${missing} missing, shown as gaps` : ''}${provenance}
    </p>`;
}
