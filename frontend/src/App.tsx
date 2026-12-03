import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ask,
  exportLayerUrl,
  fetchDemo,
  fetchHealth,
  fetchLayers,
  fetchWaterLosses,
  searchEntities,
} from './api';
import { ChatPanel, type ChatTurn } from './components/ChatPanel';
import { GovernanceModal } from './components/GovernanceModal';
import { InspectorPanel } from './components/InspectorPanel';
import { createDrawController, type DrawController, type DrawMode } from './draw';
import { LAYER_LABELS_I18N, UI_TEXT, type Lang } from './i18n';
import {
  createMap,
  DEFAULT_HIDDEN,
  LAYER_COLORS,
  LAYER_ORDER,
  type MapHandles,
} from './map';
import type {
  DemoQuestion,
  HealthResponse,
  LayerMeta,
  LayerName,
  MapAction,
  SearchHit,
  WaterLossesResponse,
} from './types';

type OverlayMode = 'none' | 'water_loss' | 'cutoff_risk';
type ChatMode = 'pinned' | 'floating' | 'closed';

export const App: React.FC = () => {
  const [lang, setLang] = useState<Lang>('en');
  const t = UI_TEXT[lang];

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [layerMetas, setLayerMetas] = useState<Record<string, LayerMeta>>({});
  const [demoQuestions, setDemoQuestions] = useState<DemoQuestion[]>([]);
  const [waterLosses, setWaterLosses] = useState<WaterLossesResponse | null>(null);
  const [fatalError, setFatalError] = useState<string | null>(null);

  const [officialOnly, setOfficialOnly] = useState(false);
  const [basemapOn, setBasemapOn] = useState(false);
  const [overlayMode, setOverlayMode] = useState<OverlayMode>('none');
  const [visibleLayers, setVisibleLayers] = useState<Record<LayerName, boolean>>(() => {
    const initial = {} as Record<LayerName, boolean>;
    for (const layer of LAYER_ORDER) {
      initial[layer] = !DEFAULT_HIDDEN.includes(layer);
    }
    return initial;
  });

  const [selectedFeatureId, setSelectedFeatureId] = useState<string | null>(null);
  const [region, setRegion] = useState<GeoJSON.Geometry | null>(null);
  const [regionLabel, setRegionLabel] = useState<string>('');
  const [drawMode, setDrawMode] = useState<DrawMode>(null);
  const [drawHint, setDrawHint] = useState<string>('');

  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<SearchHit[]>([]);
  const [searchOpen, setSearchOpen] = useState(false);
  const skipNextSearchRef = useRef(false);

  const [chatMode, setChatMode] = useState<ChatMode>('pinned');
  const [govTab, setGovTab] = useState<'ledger' | 'permit' | null>(null);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [chatBusy, setChatBusy] = useState(false);

  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapHandles | null>(null);
  const drawRef = useRef<DrawController | null>(null);

  // Initialize metadata and MapLibre canvas once.
  useEffect(() => {
    let cancelled = false;

    async function boot() {
      try {
        const [healthData, layersData, demoData, lossData] = await Promise.all([
          fetchHealth(),
          fetchLayers(),
          fetchDemo(),
          fetchWaterLosses(2023),
        ]);
        if (cancelled) return;
        setHealth(healthData);
        const metaMap: Record<string, LayerMeta> = {};
        for (const item of layersData.layers) metaMap[item.name] = item;
        setLayerMetas(metaMap);
        setDemoQuestions(demoData.questions);
        setWaterLosses(lossData);

        if (mapContainerRef.current) {
          const handles = await createMap(mapContainerRef.current, (fid) => {
            if (drawRef.current?.isActive()) return;
            setSelectedFeatureId(fid);
            handles.setHighlight([fid]);
          });
          if (cancelled) {
            handles.map.remove();
            return;
          }
          mapRef.current = handles;
          drawRef.current = createDrawController(
            handles.map,
            (geom, origin) => {
              setRegion(geom);
              setRegionLabel(geom ? origin : '');
              setDrawMode(null);
              handles.setRegion(geom);
            },
            (hint) => setDrawHint(hint),
          );
        }
      } catch (err: unknown) {
        if (!cancelled) {
          setFatalError(err instanceof Error ? err.message : String(err));
        }
      }
    }

    void boot();
    return () => {
      cancelled = true;
      mapRef.current?.map.remove();
      mapRef.current = null;
    };
  }, []);

  // Resize MapLibre when chat dock state changes.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      mapRef.current?.map.resize();
    }, 60);
    return () => window.clearTimeout(timer);
  }, [chatMode]);

  // Debounced bilingual entity search.
  useEffect(() => {
    if (skipNextSearchRef.current) {
      skipNextSearchRef.current = false;
      return;
    }
    const q = searchQuery.trim();
    if (q.length < 2) {
      setSearchResults([]);
      setSearchOpen(false);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      searchEntities(q, officialOnly, 15)
        .then((res) => {
          if (!cancelled) {
            setSearchResults(res.results);
            setSearchOpen(true);
          }
        })
        .catch(() => {
          if (!cancelled) setSearchResults([]);
        });
    }, 200);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [searchQuery, officialOnly]);

  const toggleLayer = useCallback((layer: LayerName, nextVisible?: boolean) => {
    setVisibleLayers((prev) => {
      const value = nextVisible ?? !prev[layer];
      mapRef.current?.setLayerVisible(layer, value);
      return { ...prev, [layer]: value };
    });
  }, []);

  const handleToggleOfficialOnly = useCallback(async (checked: boolean) => {
    setOfficialOnly(checked);
    await mapRef.current?.setOfficialOnly(checked);
  }, []);

  const handleToggleBasemap = useCallback((checked: boolean) => {
    setBasemapOn(checked);
    mapRef.current?.setBasemap(checked);
  }, []);

  const handleOverlayToggle = useCallback(
    async (target: Exclude<OverlayMode, 'none'>) => {
      const handles = mapRef.current;
      if (!handles || !waterLosses) return;

      if (overlayMode === target) {
        setOverlayMode('none');
        handles.setWaterLossOverlay(null);
        await handles.setDistrictCutoffOverlay(null);
        return;
      }

      if (target === 'water_loss') {
        await handles.setDistrictCutoffOverlay(null);
        const byMarz: Record<string, number> = {};
        for (const m of waterLosses.marzes) {
          if (m.water_transit_loss_pct !== null) {
            byMarz[m.feature_id] = m.water_transit_loss_pct;
          }
        }
        handles.setWaterLossOverlay(byMarz);
        handles.resetView();
        setOverlayMode('water_loss');
      } else {
        handles.setWaterLossOverlay(null);
        const byDistrict: Record<string, string> = {};
        for (const d of waterLosses.yerevan_districts) {
          byDistrict[d.feature_id] = d.cutoff_risk_level;
        }
        await handles.setDistrictCutoffOverlay(byDistrict);
        setVisibleLayers((prev) => ({
          ...prev,
          districts: true,
          residential_permits: true,
        }));
        setOverlayMode('cutoff_risk');
      }
    },
    [overlayMode, waterLosses],
  );

  const handleZoomTo = useCallback(
    (bbox?: [number, number, number, number] | null, centroid?: [number, number] | null) => {
      const handles = mapRef.current;
      if (!handles) return;
      if (bbox && bbox.length === 4) {
        const isPoint = Math.abs(bbox[2] - bbox[0]) < 1e-4 && Math.abs(bbox[3] - bbox[1]) < 1e-4;
        if (isPoint) {
          handles.fitBounds([bbox[0] - 0.025, bbox[1] - 0.02, bbox[2] + 0.025, bbox[3] + 0.02]);
        } else {
          handles.fitBounds(bbox);
        }
      } else if (centroid && centroid.length === 2) {
        handles.fitBounds([
          centroid[0] - 0.03,
          centroid[1] - 0.02,
          centroid[0] + 0.03,
          centroid[1] + 0.02,
        ]);
      }
    },
    [],
  );

  const handleSelectFeature = useCallback((fid: string, layerHint?: LayerName) => {
    if (layerHint) {
      toggleLayer(layerHint, true);
    }
    setSelectedFeatureId(fid);
    mapRef.current?.setHighlight([fid]);
  }, [toggleLayer]);

  const handleSearchPick = useCallback(
    (hit: SearchHit) => {
      skipNextSearchRef.current = true;
      setSearchOpen(false);
      setSearchResults([]);
      setSearchQuery(lang === 'hy' && hit.name_hy ? hit.name_hy : hit.name);
      handleSelectFeature(hit.id, hit.layer);
      handleZoomTo(hit.bbox, hit.centroid);
    },
    [handleSelectFeature, handleZoomTo, lang],
  );

  const applyMapActions = useCallback(
    (actions: MapAction[]) => {
      const handles = mapRef.current;
      if (!handles) return;
      for (const action of actions) {
        if (action.action === 'set_layer_visibility') {
          toggleLayer(action.layer, action.visible);
        } else if (action.action === 'highlight_features') {
          handles.setHighlight(action.feature_ids);
        } else if (action.action === 'fit_bounds') {
          handles.fitBounds(action.bbox);
        } else if (action.action === 'add_result_layer') {
          handles.setResultLayer(action.name, action.geojson);
        } else if (action.action === 'open_feature') {
          setSelectedFeatureId(action.feature_id);
        }
      }
    },
    [toggleLayer],
  );

  const handleAsk = useCallback(
    async (question: string) => {
      const handles = mapRef.current;
      const turnId = `turn-${Date.now()}`;
      setTurns((prev) => [{ id: turnId, question, pending: true }, ...prev]);
      setChatBusy(true);
      try {
        const context = {
          region,
          selected_feature_ids: selectedFeatureId ? [selectedFeatureId] : [],
          viewport: handles ? handles.viewport() : null,
          visible_layers: handles ? handles.visibleLayers() : [],
          filters: { official_only: officialOnly },
          time_range: null,
        };
        const response = await ask(question, context, officialOnly);
        setTurns((prev) =>
          prev.map((item) =>
            item.id === turnId ? { ...item, pending: false, response } : item,
          ),
        );
        applyMapActions(response.map_actions);
      } catch (err: unknown) {
        const message = err instanceof Error ? err.message : String(err);
        setTurns((prev) =>
          prev.map((item) =>
            item.id === turnId ? { ...item, pending: false, error: message } : item,
          ),
        );
      } finally {
        setChatBusy(false);
      }
    },
    [applyMapActions, officialOnly, region, selectedFeatureId],
  );

  const featureName = useCallback((fid: string) => {
    const feat = mapRef.current?.featureById(fid);
    const props = feat?.properties as { name?: string; name_hy?: string } | undefined;
    if (!props) return fid;
    return lang === 'hy' && props.name_hy ? props.name_hy : props.name || fid;
  }, [lang]);

  const datasetSummary = useMemo(() => {
    if (!health) return '';
    const d = health.data;
    const dbTag = d.backend === 'postgis' ? 'PostGIS' : 'Seed';
    return `${d.features.toLocaleString()} entities · ${d.observations.toLocaleString()} obs · ${d.relations.toLocaleString()} relations · ${d.residential_developments} developments · ${dbTag}`;
  }, [health]);

  if (fatalError) {
    return <div className="fatal">Failed to initialize OpenWater Armenia:\n{fatalError}</div>;
  }

  const appClass =
    chatMode === 'closed'
      ? 'chat-closed'
      : chatMode === 'floating'
      ? 'chat-floating'
      : '';

  return (
    <div id="app" className={appClass}>
      <header id="topbar">
        <div className="brand-block">
          <h1>{t.brand}</h1>
          <span className="brand-sub">{t.subtitle}</span>
        </div>

        <div className="search-wrap">
          <input
            id="global-search"
            type="search"
            value={searchQuery}
            placeholder={t.searchPlaceholder}
            onFocus={() => searchResults.length > 0 && setSearchOpen(true)}
            onChange={(e) => setSearchQuery(e.target.value)}
            aria-label="Search entities"
          />
          {searchOpen && searchResults.length > 0 && (
            <ul className="search-dropdown" role="listbox">
              {searchResults.map((hit) => (
                <li key={hit.id}>
                  <button
                    type="button"
                    className="search-hit-btn"
                    onClick={() => handleSearchPick(hit)}
                  >
                    <span className="hit-name">
                      {lang === 'hy' && hit.name_hy ? hit.name_hy : hit.name}
                    </span>
                    <span className="hit-meta">
                      <span className={`badge badge-${hit.status}`}>{hit.status}</span>
                      <span>{hit.layer}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="gov-actions">
          <button
            id="open-ledger-btn"
            type="button"
            className="gov-btn"
            onClick={() => setGovTab('ledger')}
          >
            {lang === 'hy' ? 'Հաշվեկշիռ' : 'Water Ledger'}
          </button>
          <button
            id="open-permit-sim-btn"
            type="button"
            className="gov-btn gov-btn-accent"
            onClick={() => setGovTab('permit')}
          >
            {lang === 'hy' ? 'Թույլտվության ստուգիչ' : 'Permit Checker'}
          </button>
        </div>

        <label className="official-pill" htmlFor="official-only-toggle">
          <input
            id="official-only-toggle"
            type="checkbox"
            checked={officialOnly}
            onChange={(e) => void handleToggleOfficialOnly(e.target.checked)}
          />
          <span>{t.officialOnly}</span>
        </label>

        <div className="lang-switch" role="group" aria-label="Language">
          <button
            id="lang-en"
            type="button"
            className={lang === 'en' ? 'lang-btn active' : 'lang-btn'}
            onClick={() => setLang('en')}
          >
            EN
          </button>
          <button
            id="lang-hy"
            type="button"
            className={lang === 'hy' ? 'lang-btn active' : 'lang-btn'}
            onClick={() => setLang('hy')}
          >
            Հայ
          </button>
        </div>

        <div id="dataset-summary" className="muted small">
          {datasetSummary}
        </div>
      </header>

      <aside id="sidebar-left">
        <section className="panel" id="hotspots-panel">
          <h2>{t.overlays}</h2>
          <p className="muted tiny">{t.overlayHint}</p>
          <div className="stack-btns">
            <button
              id="overlay-loss-btn"
              type="button"
              className={overlayMode === 'water_loss' ? 'scenario-button active' : 'scenario-button'}
              onClick={() => void handleOverlayToggle('water_loss')}
            >
              {overlayMode === 'water_loss' ? `${t.hideOverlay}: ` : ''}
              {t.lossOverlayBtn}
            </button>
            <button
              id="overlay-cutoff-btn"
              type="button"
              className={
                overlayMode === 'cutoff_risk' ? 'scenario-button active' : 'scenario-button'
              }
              onClick={() => void handleOverlayToggle('cutoff_risk')}
            >
              {overlayMode === 'cutoff_risk' ? `${t.hideOverlay}: ` : ''}
              {t.cutoffOverlayBtn}
            </button>
          </div>

          {overlayMode === 'water_loss' && waterLosses && (
            <div className="overlay-summary">
              <div className="scenario-banner">
                <strong>Armstat 2023 Official Transit Losses</strong> — Lori{' '}
                {waterLosses.national_summary.highest_loss_marz_pct}% · Veolia system NRW ~
                {waterLosses.national_summary.veolia_system_nrw_context_pct}%.
              </div>
              <div className="scenario-scale">
                <span>10%</span>
                <div className="ramp" />
                <span>65%+</span>
              </div>
              <table className="scenario-table">
                <tbody>
                  {waterLosses.marzes.slice(0, 6).map((m) => (
                    <tr key={m.feature_id}>
                      <td>
                        <button
                          type="button"
                          className="link-button"
                          onClick={() => handleSelectFeature(m.feature_id, 'admin')}
                        >
                          {lang === 'hy' && m.name_hy ? m.name_hy : m.name}
                        </button>
                      </td>
                      <td className="num">
                        {m.water_transit_loss_pct !== null
                          ? `${m.water_transit_loss_pct.toFixed(1)}%`
                          : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {overlayMode === 'cutoff_risk' && waterLosses && (
            <div className="overlay-summary">
              <div className="scenario-banner">
                <strong>2020–2026 Residential Load vs Veolia Cutoff Zones</strong> — SNiP 200
                L/p/d norm estimates (not metered).
              </div>
              <button
                type="button"
                className="defanse-jump"
                onClick={() => {
                  handleSelectFeature('residential:defanse-housing', 'residential_permits');
                  handleZoomTo(null, [44.4555, 40.2035]);
                }}
              >
                Inspect Defanse Housing (Ajapnyak · 3.29 mln m³/yr norm) →
              </button>
              <table className="scenario-table">
                <tbody>
                  {waterLosses.yerevan_districts.slice(0, 6).map((d) => (
                    <tr key={d.feature_id}>
                      <td>
                        <button
                          type="button"
                          className="link-button"
                          onClick={() => handleSelectFeature(d.feature_id, 'districts')}
                        >
                          {lang === 'hy' ? d.name_hy : d.name_en}
                        </button>
                      </td>
                      <td>
                        <span className={`risk-pill risk-${d.cutoff_risk_level}`}>
                          {d.cutoff_risk_level}
                        </span>
                      </td>
                      <td className="num">{d.residential_demand_norm_mcm_year.toFixed(2)} mcm</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="panel" id="layer-controls">
          <div className="panel-head">
            <h2>{t.layers}</h2>
            <button
              type="button"
              className="mini-btn"
              onClick={() => mapRef.current?.resetView()}
            >
              Reset view
            </button>
          </div>

          {LAYER_ORDER.map((layer) => {
            const meta = layerMetas[layer];
            const info = LAYER_LABELS_I18N[layer];
            const count = meta
              ? officialOnly
                ? meta.official_count
                : meta.feature_count
              : 0;
            return (
              <div key={layer} className="layer-item">
                <label className="checkbox layer-check">
                  <input
                    type="checkbox"
                    data-layer={layer}
                    checked={visibleLayers[layer]}
                    onChange={(e) => toggleLayer(layer, e.target.checked)}
                  />
                  <span className="swatch" style={{ background: LAYER_COLORS[layer] }} />
                  <span className="layer-label">
                    {lang === 'hy' ? info.hy : info.en}
                    <span className="muted tiny"> ({count})</span>
                  </span>
                </label>
                <div className="layer-actions">
                  {meta && !meta.redistributable ? (
                    <span className="view-only-tag" title="Municipal view-only layer">
                      {t.viewOnly}
                    </span>
                  ) : (
                    <>
                      <a
                        className="export-link"
                        href={exportLayerUrl(layer, 'csv', officialOnly)}
                        download
                      >
                        CSV
                      </a>
                      <a
                        className="export-link"
                        href={exportLayerUrl(layer, 'geojson', officialOnly)}
                        download
                      >
                        JSON
                      </a>
                    </>
                  )}
                </div>
              </div>
            );
          })}

          <label className="checkbox basemap-toggle">
            <input
              type="checkbox"
              checked={basemapOn}
              onChange={(e) => handleToggleBasemap(e.target.checked)}
            />
            <span className="small muted">OSM raster basemap (requires internet)</span>
          </label>
        </section>

        <section className="panel" id="draw-controls">
          <h2>{t.selectRegion}</h2>
          <div className="button-row">
            {(['polygon', 'rectangle', 'circle'] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                data-draw={mode}
                className={drawMode === mode ? 'active' : ''}
                onClick={() => {
                  const next = drawMode === mode ? null : mode;
                  setDrawMode(next);
                  drawRef.current?.setMode(next);
                }}
              >
                {mode === 'rectangle' ? t.rectangle : mode[0].toUpperCase() + mode.slice(1)}
              </button>
            ))}
            <button
              type="button"
              data-draw="clear"
              className="secondary"
              onClick={() => {
                setDrawMode(null);
                drawRef.current?.clear();
              }}
            >
              {t.clear}
            </button>
          </div>
          <p id="draw-hint" className="hint">
            {drawHint}
          </p>
          <div className={region ? 'region-status active' : 'region-status'}>
            <span className="dot" />
            {region ? `${t.drawnRegion} (${regionLabel})` : t.noRegion}
          </div>
        </section>

        <InspectorPanel
          featureId={selectedFeatureId}
          lang={lang}
          officialOnly={officialOnly}
          onSelectFeature={(id) => handleSelectFeature(id)}
          onHighlightConnected={(ids) => {
            mapRef.current?.setHighlight(ids);
          }}
          onZoomToFeature={(bbox, centroid) => handleZoomTo(bbox, centroid)}
        />
      </aside>

      <main id="map">
        <div ref={mapContainerRef} className="map-canvas" />
        <button
          id="chat-open"
          type="button"
          className={chatMode === 'closed' ? 'visible' : ''}
          onClick={() => setChatMode('pinned')}
        >
          {t.askMap}
        </button>

        {overlayMode !== 'none' && (
          <div className="map-floating-legend">
            {overlayMode === 'water_loss' ? (
              <>
                <strong>Armstat 2023 Transit Loss %</strong>
                <div className="legend-row">
                  <span className="legend-dot" style={{ background: '#fef3c7' }} /> 10–25%
                  <span className="legend-dot" style={{ background: '#fb923c' }} /> 35–45%
                  <span className="legend-dot" style={{ background: '#991b1b' }} /> 55–65%+
                </div>
              </>
            ) : (
              <>
                <strong>Yerevan Cutoff Risk & Residential Load</strong>
                <div className="legend-row">
                  <span className="legend-dot" style={{ background: '#dc2626' }} /> {t.highRisk}
                  <span className="legend-dot" style={{ background: '#f97316' }} /> {t.elevatedRisk}
                  <span className="legend-dot" style={{ background: '#eab308' }} /> {t.moderateRisk}
                </div>
              </>
            )}
          </div>
        )}
      </main>

      <ChatPanel
        lang={lang}
        chatMode={chatMode}
        onTogglePin={() => setChatMode((m) => (m === 'pinned' ? 'floating' : 'pinned'))}
        onClose={() => setChatMode('closed')}
        demoQuestions={demoQuestions}
        turns={turns}
        busy={chatBusy}
        onAsk={(q) => void handleAsk(q)}
        onSelectFeature={(id) => handleSelectFeature(id)}
        featureName={featureName}
      />

      <GovernanceModal
        openTab={govTab}
        lang={lang}
        onClose={() => setGovTab(null)}
        onSwitchTab={(tab) => setGovTab(tab)}
        onSelectFeature={(id) => handleSelectFeature(id)}
      />
    </div>
  );
};
