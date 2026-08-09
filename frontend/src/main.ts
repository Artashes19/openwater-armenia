import 'maplibre-gl/dist/maplibre-gl.css';
import './styles.css';

import { ask, fetchDemo, fetchFeature, fetchHealth, fetchObservations, fetchSources, fetchWaterBalance } from './api';
import { createDrawController, type DrawMode } from './draw';
import { createMap, LAYER_LABELS, LAYER_ORDER, LAYER_COLORS, type MapHandles } from './map';
import { escapeHtml, renderAnswer, renderFeatureDetails, renderHighlightedFeatures, renderObservationChart } from './panels';
import type { AgentResponse, DemoQuestion, LayerName, MapContext, Source } from './types';

const $ = <T extends HTMLElement>(selector: string): T => {
  const element = document.querySelector<T>(selector);
  if (!element) throw new Error(`Missing element: ${selector}`);
  return element;
};

let handles: MapHandles;
let sources: Record<string, Source> = {};
let region: GeoJSON.Geometry | null = null;
let regionOrigin = 'none';
let selectedFeatureIds: string[] = [];
let defaultMetric = 'discharge_m3s';

async function boot(): Promise<void> {
  const health = await fetchHealth();
  defaultMetric = health.data.metrics[0] ?? 'discharge_m3s';
  // Official and modelled values coexist, so the summary reports the split
  // rather than labelling everything with whichever is more common.
  const official = health.data.observations_by_status?.official ?? 0;
  const provenance = official
    ? `${health.data.observations.toLocaleString()} observations (${official.toLocaleString()} official)`
    : `${health.data.observations.toLocaleString()} modelled observations`;
  const permitSummary = typeof health.data.permits === 'number'
    ? ` · ${health.data.permits.toLocaleString()} Yerevan permit rows`
    : '';
  $('#dataset-summary').textContent =
    `${health.data.features} features${permitSummary} · ${provenance} · ` +
    `${health.data.time_range.start} to ${health.data.time_range.end}`;

  if (!health.agent.configured) {
    showAgentNotice('DEEPSEEK_API_KEY is not set, so the agent is disabled. The map and layers still work.');
  }

  handles = await createMap($('#map'), onFeatureClick);
  sources = Object.fromEntries((await fetchSources()).sources.map((s) => [s.id, s]));

  buildLayerControls();
  buildDrawControls();
  await buildDemoQuestions();

  buildChatControls();
  buildScenarioControls();

  $('#ask-button').addEventListener('click', () => void onAsk());
  $('#question').addEventListener('keydown', (event) => {
    const keyboard = event as KeyboardEvent;
    if (keyboard.key === 'Enter' && (keyboard.metaKey || keyboard.ctrlKey)) void onAsk();
  });

  updateRegionStatus();
}

// -- layers -----------------------------------------------------------------
function buildLayerControls(): void {
  const container = $('#layer-controls');
  // 'admin' has no toggle: its marz outlines are context rather than a dataset
  // to switch on and off, and the OSM basemap already carries place names.
  container.innerHTML = LAYER_ORDER.filter((layer) => layer !== 'admin').map(
    (layer) => `
      <label class="checkbox">
        <input type="checkbox" data-layer="${layer}" ${handles.isLayerVisible(layer) ? 'checked' : ''} />
        <span class="swatch" style="background:${LAYER_COLORS[layer]}"></span>
        <span>${LAYER_LABELS[layer]}</span>
      </label>`,
  ).join('');

  container.querySelectorAll<HTMLInputElement>('input[data-layer]').forEach((input) => {
    input.addEventListener('change', () => {
      handles.setLayerVisible(input.dataset.layer as LayerName, input.checked);
    });
  });
}

function syncLayerCheckbox(layer: LayerName, visible: boolean): void {
  const input = document.querySelector<HTMLInputElement>(`input[data-layer="${layer}"]`);
  if (input) input.checked = visible;
}

// -- chat panel -------------------------------------------------------------
// Three states, because the panel competes with the map for width:
//   pinned    docked in the grid, map narrower  (default)
//   floating  overlays the map, map full width
//   closed    hidden, reopened from the button over the map
function buildChatControls(): void {
  const app = $('#app');
  const openButton = $('#chat-open');
  const pinButton = $('#chat-pin');

  const setOpen = (open: boolean) => {
    app.classList.toggle('chat-closed', !open);
    openButton.classList.toggle('visible', !open);
    // The map keeps its own size, so it has to be told the box changed.
    setTimeout(() => handles.map.resize(), 220);
  };

  const setPinned = (pinned: boolean) => {
    app.classList.toggle('chat-floating', !pinned);
    pinButton.textContent = pinned ? 'Pinned' : 'Floating';
    pinButton.setAttribute('aria-pressed', String(pinned));
    pinButton.title = pinned
      ? 'Unpin — let the chat float over the map'
      : 'Pin — dock the chat beside the map';
    setTimeout(() => handles.map.resize(), 220);
  };

  $('#chat-close').addEventListener('click', () => setOpen(false));
  openButton.addEventListener('click', () => setOpen(true));
  pinButton.addEventListener('click', () => {
    setPinned(app.classList.contains('chat-floating'));
  });

  setPinned(true);
  setOpen(true);
}

// -- scenario heatmap -------------------------------------------------------
// Served from /api/scenario rather than /api/layers: it is an INDICATOR built
// on top of the data, not a measured series, so it stays out of the layer list
// and the agent's tools. Demand is official Armstat consumption; supply is a
// rainfall estimate, and the banner says which is which.
function buildScenarioControls(): void {
  const button = $('#heatmap-toggle') as HTMLButtonElement;
  const legend = $('#heatmap-legend');
  let on = false;

  button.addEventListener('click', async () => {
    if (on) {
      handles.setStressHeatmap(null);
      legend.innerHTML = '';
      button.textContent = 'Show water-stress heatmap';
      button.classList.remove('active');
      on = false;
      return;
    }

    button.disabled = true;
    legend.innerHTML = '<span class="muted small">Computing…</span>';
    try {
      const scenario = await fetchWaterBalance(2023);
      const byId: Record<string, number> = {};
      for (const marz of scenario.marzes) {
        if (marz.stress_index !== null) byId[marz.feature_id] = marz.stress_index;
      }
      handles.setStressHeatmap(byId);

      const rows = scenario.marzes
        .filter((m) => m.demand_supply_ratio !== null)
        .map(
          (m) => `<tr>
            <td>${escapeHtml(m.name)}</td>
            <td class="num">${(m.demand_supply_ratio as number).toFixed(2)}×</td>
            <td class="num agri">${m.agriculture_share_pct ?? '–'}%</td>
          </tr>`,
        )
        .join('');

      legend.innerHTML = `
        <div class="scenario-banner">Official Armstat water use (${scenario.year})
          against rainfall-derived supply. Demand is measured; supply is
          modelled and ignores rivers rising outside the marz.</div>
        <div class="scenario-headrow"><span>marz</span><span>use ÷ supply</span><span>agri</span></div>
        <div class="scenario-scale">
          <span>less</span><i class="ramp"></i><span>more</span>
        </div>
        <table class="scenario-table"><tbody>${rows}</tbody></table>
        <details class="scenario-limits">
          <summary>What this does not show</summary>
          <ul>${scenario.limitations.map((l) => `<li>${escapeHtml(l)}</li>`).join('')}</ul>
        </details>`;
      button.textContent = 'Hide water-stress heatmap';
      button.classList.add('active');
      on = true;
    } catch (error) {
      legend.innerHTML = `<span class="error">${escapeHtml((error as Error).message)}</span>`;
    } finally {
      button.disabled = false;
    }
  });
}

// -- region -----------------------------------------------------------------
function buildDrawControls(): void {
  const controller = createDrawController(
    handles.map,
    (geometry, origin) => {
      region = geometry;
      regionOrigin = geometry ? origin : 'none';
      handles.setRegion(geometry);
      updateRegionStatus();
      syncDrawButtons(null);
    },
    (hint) => {
      $('#draw-hint').textContent = hint;
    },
  );

  document.querySelectorAll<HTMLButtonElement>('[data-draw]').forEach((button) => {
    button.addEventListener('click', () => {
      const action = button.dataset.draw as DrawMode | 'clear';
      if (action === 'clear') {
        controller.clear();
        handles.setHighlight([]);
        handles.setResultLayer('', null);
        syncDrawButtons(null);
        return;
      }
      const next = controller.mode() === action ? null : action;
      controller.setMode(next);
      syncDrawButtons(next);
    });
  });

  drawController = controller;
}

let drawController: ReturnType<typeof createDrawController>;

function syncDrawButtons(active: DrawMode): void {
  document.querySelectorAll<HTMLButtonElement>('[data-draw]').forEach((button) => {
    button.classList.toggle('active', button.dataset.draw === active);
  });
}

function updateRegionStatus(): void {
  const status = $('#region-status');
  if (region) {
    status.innerHTML = `<span class="dot"></span> Active region: <strong>${escapeHtml(regionOrigin)}</strong>`;
    status.classList.add('active');
  } else if (selectedFeatureIds.length) {
    status.innerHTML = `<span class="dot"></span> Using selected feature`;
    status.classList.add('active');
  } else {
    status.innerHTML = 'No region selected — questions will cover all of Armenia.';
    status.classList.remove('active');
  }
}

// -- feature selection ------------------------------------------------------
async function onFeatureClick(featureId: string): Promise<void> {
  if (drawController?.isActive()) return; // drawing takes priority over selection
  selectedFeatureIds = [featureId];
  handles.setHighlight([featureId]);
  updateRegionStatus();
  await showFeatureDetails(featureId);
}

async function showFeatureDetails(featureId: string): Promise<void> {
  const panel = $('#feature-details');
  panel.innerHTML = '<span class="muted">Loading…</span>';
  try {
    const detail = await fetchFeature(featureId);
    const feature = detail.features[0];
    if (!feature) {
      panel.innerHTML = '<span class="muted">Feature not found.</span>';
      return;
    }
    panel.innerHTML = renderFeatureDetails(feature, { ...sources, ...detail.sources });

    const metrics = (feature.available_metrics as string[]) ?? [];
    const chartHost = document.querySelector('#feature-chart');
    if (chartHost && metrics.length) {
      const metric = metrics.includes(defaultMetric) ? defaultMetric : metrics[0];
      const data = await fetchObservations(featureId, metric);
      const unit = data.observations[0]?.unit ?? '';
      chartHost.innerHTML = renderObservationChart(data.observations, metric, unit);
    } else if (chartHost) {
      chartHost.innerHTML = '<p class="muted small">No observations for this feature.</p>';
    }
  } catch (error) {
    panel.innerHTML = `<span class="error">${escapeHtml((error as Error).message)}</span>`;
  }
}

// -- agent ------------------------------------------------------------------
function currentContext(): MapContext {
  return {
    region,
    selected_feature_ids: selectedFeatureIds,
    viewport: handles.viewport(),
    visible_layers: handles.visibleLayers(),
    filters: {},
    time_range: null,
  };
}

async function onAsk(): Promise<void> {
  const question = ($('#question') as HTMLTextAreaElement).value.trim();
  if (!question) return;

  const panel = $('#answer-panel');
  const button = $('#ask-button') as HTMLButtonElement;
  button.disabled = true;
  panel.innerHTML = '<h2>Answer</h2><p class="muted">Running deterministic tools…</p>';
  // The old answer's selection is not this answer's selection. Say so while the
  // new one runs rather than leaving the previous feature sitting there.
  $('#feature-details').innerHTML = '<span class="muted">Answering…</span>';

  try {
    const response = await ask(question, currentContext());
    panel.innerHTML = renderAnswer(response);
    wireEvidenceButtons(panel);
    const highlighted = await applyMapActions(response);
    await syncSelectionPanel(highlighted);
  } catch (error) {
    panel.innerHTML = `<h2>Answer</h2><div class="error">${escapeHtml((error as Error).message)}</div>`;
    $('#feature-details').innerHTML = '<span class="muted">Click a feature on the map.</span>';
  } finally {
    button.disabled = false;
  }
}

function wireEvidenceButtons(panel: HTMLElement): void {
  panel.querySelectorAll<HTMLButtonElement>('button[data-highlight]').forEach((button) => {
    button.addEventListener('click', () => {
      const ids = (button.dataset.highlight ?? '').split(',').filter(Boolean);
      handles.setHighlight(ids);
    });
  });
}

async function applyMapActions(response: AgentResponse): Promise<string[] | null> {
  // The agent often emits one highlight action per group it found. They are
  // parts of a single result, so they accumulate rather than replace.
  const highlighted = new Set<string>();
  let openedExplicitly = false;

  for (const action of response.map_actions) {
    switch (action.action) {
      case 'highlight_features':
        action.feature_ids.forEach((id) => highlighted.add(id));
        handles.setHighlight([...highlighted]);
        break;
      case 'fit_bounds':
        handles.fitBounds(action.bbox);
        break;
      case 'set_layer_visibility':
        handles.setLayerVisible(action.layer, action.visible);
        syncLayerCheckbox(action.layer, action.visible);
        break;
      case 'add_result_layer':
        handles.setResultLayer(action.name, action.geojson);
        break;
      case 'open_feature':
        selectedFeatureIds = [action.feature_id];
        openedExplicitly = true;
        await showFeatureDetails(action.feature_id);
        break;
      case 'open_chart': {
        const featureId = action.feature_ids[0];
        if (featureId) {
          openedExplicitly = true;
          await showFeatureDetails(featureId);
        }
        break;
      }
    }
  }
  // null means the panel is already showing what the answer opened. Returning
  // an empty array here instead would read as "nothing was highlighted" and
  // overwrite those details with the placeholder.
  return openedExplicitly ? null : [...highlighted];
}

/** Keep the "Selected feature" panel in step with the answer on screen.
 *
 * It used to update only on a map click or the rarer open_feature action, so
 * after a question that merely highlighted features the panel went on
 * describing something from an earlier question — stale, and contradicted by
 * the map beside it.
 */
async function syncSelectionPanel(highlighted: string[] | null): Promise<void> {
  if (highlighted === null) return; // open_feature already filled the panel
  const panel = $('#feature-details');

  if (!highlighted.length) {
    // Nothing named. Clearing beats leaving a feature the answer never mentions.
    panel.innerHTML = '<span class="muted">Click a feature on the map.</span>';
    return;
  }

  if (highlighted.length === 1) {
    await showFeatureDetails(highlighted[0]);
    return;
  }

  const resolved = highlighted
    .map((id) => {
      const feature = handles.featureById(id);
      const props = (feature?.properties ?? {}) as { name?: string; kind?: string };
      return { id, name: props.name ?? id, kind: props.kind ?? 'feature' };
    })
    .slice(0, 40);

  panel.innerHTML = renderHighlightedFeatures(resolved, highlighted.length);
  panel.querySelectorAll<HTMLButtonElement>('[data-feature-id]').forEach((button) => {
    button.addEventListener('click', () => {
      void onFeatureClick(button.dataset.featureId as string);
    });
  });
}

// -- demo questions ---------------------------------------------------------
async function buildDemoQuestions(): Promise<void> {
  const demo = await fetchDemo();
  const container = $('#demo-questions');
  container.innerHTML = demo.questions
    .map(
      (question: DemoQuestion) =>
        `<button class="demo-question" data-question="${escapeHtml(question.question)}">
           ${escapeHtml(question.question)}
         </button>`,
    )
    .join('');

  container.querySelectorAll<HTMLButtonElement>('.demo-question').forEach((button) => {
    button.addEventListener('click', () => {
      ($('#question') as HTMLTextAreaElement).value = button.dataset.question ?? '';
      // The fixed questions assume the fixed demo region, so set it if the user
      // has not drawn one of their own.
      if (!region) {
        region = demo.region;
        regionOrigin = 'demo area';
        handles.setRegion(region);
        handles.fitBounds(bboxOf(demo.region));
        updateRegionStatus();
      }
      void onAsk();
    });
  });
}

function bboxOf(geometry: GeoJSON.Geometry): [number, number, number, number] {
  const coordinates = (geometry as GeoJSON.Polygon).coordinates.flat();
  const lons = coordinates.map((position) => position[0]);
  const lats = coordinates.map((position) => position[1]);
  return [Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats)];
}

function showAgentNotice(message: string): void {
  $('#answer-panel').innerHTML = `<h2>Answer</h2><div class="notice">${escapeHtml(message)}</div>`;
}

boot().catch((error: unknown) => {
  document.body.innerHTML = `<pre class="fatal">Failed to start:\n${escapeHtml(
    (error as Error).message,
  )}</pre>`;
});
