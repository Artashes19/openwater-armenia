/**
 * Rendering for the result and source panels.
 *
 * Everything here escapes its input: answers, evidence and feature names all
 * originate outside the app (model output and OSM data) and must never be
 * injected as markup.
 */
import { renderChart } from './chart';
import type { AgentResponse, Observation, Source } from './types';

export function escapeHtml(value: unknown): string {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

const STATUS_LABELS: Record<Source['status'], string> = {
  official: 'Official',
  secondary: 'Secondary',
  derived: 'Derived',
  simulated: 'Simulated',
};

export function renderSourceBadge(status: Source['status']): string {
  return `<span class="badge badge-${status}">${STATUS_LABELS[status]}</span>`;
}

export function renderAnswer(response: AgentResponse): string {
  const evidence = response.evidence.length
    ? `<ul class="evidence">${response.evidence
        .map(
          (item) => `<li>
            <span>${escapeHtml(item.statement)}</span>
            ${
              item.feature_ids.length
                ? `<button class="link-button" data-highlight="${escapeHtml(item.feature_ids.join(','))}">
                     show ${item.feature_ids.length} on map</button>`
                : ''
            }
            ${
              item.source_ids.length
                ? `<span class="source-refs">${item.source_ids.map((id) => `<code>${escapeHtml(id)}</code>`).join(' ')}</span>`
                : '<span class="source-refs warn">no source cited</span>'
            }
          </li>`,
        )
        .join('')}</ul>`
    : '<p class="muted">No structured evidence returned.</p>';

  const limitations = `<ul class="limitations">${response.limitations
    .map((item) => `<li>${escapeHtml(item)}</li>`)
    .join('')}</ul>`;

  const operations = response.operations.length
    ? `<ol class="operations">${response.operations
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join('')}</ol>`
    : '<p class="muted">No tools were called.</p>';

  const sources = response.sources.length
    ? `<ul class="sources">${response.sources
        .map(
          (source) => `<li>
            ${renderSourceBadge(source.status)}
            <a href="${escapeHtml(source.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(source.name)}</a>
            <div class="muted small">${escapeHtml(source.organization)} · retrieved ${escapeHtml(source.retrieved_at)}${
              source.license ? ` · ${escapeHtml(source.license)}` : ''
            }</div>
            ${source.notes ? `<div class="muted small">${escapeHtml(source.notes)}</div>` : ''}
          </li>`,
        )
        .join('')}</ul>`
    : '<p class="muted">No sources referenced.</p>';

  const warnings = response.warnings.length
    ? `<div class="warnings"><strong>Checks</strong><ul>${response.warnings
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join('')}</ul></div>`
    : '';

  return `
    <h2>Answer</h2>
    <div class="answer">${escapeHtml(response.answer).replace(/\n/g, '<br />')}</div>
    <div class="meta muted small">
      Region: ${escapeHtml(response.region.label)} ·
      ${response.tool_call_count} tool call(s) ·
      ${escapeHtml(response.model)}
    </div>
    ${warnings}
    <h3>Evidence</h3>${evidence}
    <h3>Limitations</h3>${limitations}
    <h3>Operations</h3>${operations}
    <h3>Sources</h3>${sources}`;
}

export function renderFeatureDetails(
  feature: Record<string, unknown>,
  sources: Record<string, Source>,
): string {
  const skip = new Set(['id', 'name', 'kind', 'layer', 'source_id', 'name_hy', 'properties']);
  const properties = (feature.properties as Record<string, unknown>) ?? {};
  const rows = [
    ...Object.entries(feature).filter(([key]) => !skip.has(key)),
    ...Object.entries(properties),
  ]
    .filter(([, value]) => value !== null && value !== undefined && value !== '')
    .map(
      ([key, value]) =>
        `<tr><th>${escapeHtml(key.replace(/_/g, ' '))}</th><td>${escapeHtml(
          Array.isArray(value) ? value.join(', ') : value,
        )}</td></tr>`,
    )
    .join('');

  const source = sources[feature.source_id as string];

  // A derived location must announce itself here, not only in the source
  // catalogue — this panel is where someone decides whether to trust a value.
  const derivedNotice = feature.kind === 'station'
    ? `<div class="provenance-notice">
         <strong>Not an official monitoring gauge.</strong>
         Location status: derived — a real settlement placed on the nearest real river.
         Values here are ERA5-Land model estimates for this position, not instrument readings.
       </div>`
    : '';

  const permitLocationNotice = feature.kind === 'permit_location'
    ? `<div class="provenance-notice">
         <strong>Candidate holder/facility location—not a permit intake.</strong>
         This point comes from a name match to a mapped company or facility. It does not
         locate a well, abstraction point, discharge outlet, or actual water use.
       </div>`
    : '';

  return `
    <div class="feature-title">
      <strong>${escapeHtml(feature.name)}</strong>
      ${feature.name_hy ? `<span class="muted"> · ${escapeHtml(feature.name_hy)}</span>` : ''}
    </div>
    <div class="muted small">${escapeHtml(feature.kind)} · <code>${escapeHtml(feature.id)}</code></div>
    ${source ? `<div class="small">${renderSourceBadge(source.status)} ${escapeHtml(source.name)}</div>` : ''}
    ${derivedNotice}
    ${permitLocationNotice}
    <table class="props">${rows}</table>
    <div id="feature-chart"></div>`;
}

/** What the last answer put on the map, when it named more than one feature.
 *
 * Showing the details of one arbitrary feature out of forty would be a guess at
 * which one the user cares about, so the panel lists them and lets the user
 * pick. Each row carries its id, which is what the click handler needs.
 */
export function renderHighlightedFeatures(
  features: { id: string; name: string; kind: string }[],
  total: number,
): string {
  const shown = features
    .map(
      (feature) => `
      <li>
        <button type="button" class="link-button" data-feature-id="${escapeHtml(feature.id)}">
          ${escapeHtml(feature.name || feature.id)}
        </button>
        <span class="muted small"> · ${escapeHtml(feature.kind)}</span>
      </li>`,
    )
    .join('');

  const more = total > features.length
    ? `<p class="muted small">…and ${total - features.length} more highlighted on the map.</p>`
    : '';

  return `
    <div class="muted small">The answer highlighted ${total} feature${total === 1 ? '' : 's'}.
      Pick one to see its details and chart.</div>
    <ul class="feature-list">${shown}</ul>
    ${more}`;
}

export function renderObservationChart(
  observations: Observation[],
  metric: string,
  unit: string,
): string {
  return renderChart(observations, metric, unit);
}
