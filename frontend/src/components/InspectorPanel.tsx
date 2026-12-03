import React, { useEffect, useState } from 'react';
import { fetchEntityDossier, fetchFeature, fetchObservations, fetchRelations } from '../api';
import { renderChart } from '../chart';
import { UI_TEXT, type Lang } from '../i18n';
import type {
  EntityRelationsResponse,
  FeatureDetailRecord,
  Observation,
  Source,
} from '../types';

interface InspectorPanelProps {
  featureId: string | null;
  lang: Lang;
  officialOnly: boolean;
  onSelectFeature: (id: string) => void;
  onHighlightConnected: (ids: string[]) => void;
  onZoomToFeature: (bbox?: [number, number, number, number], centroid?: [number, number]) => void;
}

const SKIP_PROPS = new Set([
  'id',
  'source_id',
  'source_url',
  'document_ref',
  'retrieved_at',
  'status',
  'trust_tier',
  'name',
  'name_hy',
  'kind',
]);

export const InspectorPanel: React.FC<InspectorPanelProps> = ({
  featureId,
  lang,
  officialOnly,
  onSelectFeature,
  onHighlightConnected,
  onZoomToFeature,
}) => {
  const t = UI_TEXT[lang];
  const [tab, setTab] = useState<'details' | 'chart' | 'relations'>('details');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [record, setRecord] = useState<FeatureDetailRecord | null>(null);
  const [source, setSource] = useState<Source | null>(null);

  const [selectedMetric, setSelectedMetric] = useState<string>('');
  const [observations, setObservations] = useState<Observation[]>([]);
  const [obsLoading, setObsLoading] = useState(false);

  const [relations, setRelations] = useState<EntityRelationsResponse | null>(null);
  const [relLoading, setRelLoading] = useState(false);
  const [dossierBusy, setDossierBusy] = useState(false);

  const handleDownloadDossier = async () => {
    if (!record) return;
    setDossierBusy(true);
    try {
      const dossier = await fetchEntityDossier(record.id, officialOnly);
      const blob = new Blob([JSON.stringify(dossier, null, 2)], {
        type: 'application/json;charset=utf-8',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `openwater_dossier_${record.id.replace(/[^a-zA-Z0-9_-]/g, '_')}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } finally {
      setDossierBusy(false);
    }
  };

  useEffect(() => {
    if (!featureId) {
      setRecord(null);
      setSource(null);
      setRelations(null);
      setObservations([]);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setTab('details');
    setRelations(null);
    setObservations([]);

    fetchFeature(featureId)
      .then((data) => {
        if (cancelled) return;
        const first = data.features[0] ?? null;
        setRecord(first);
        setSource(first ? data.sources[first.source_id] ?? null : null);
        if (first && first.available_metrics.length > 0) {
          setSelectedMetric(first.available_metrics[0]);
        } else {
          setSelectedMetric('');
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [featureId]);

  useEffect(() => {
    if (tab !== 'chart' || !record || !selectedMetric) return;
    let cancelled = false;
    setObsLoading(true);
    fetchObservations(record.id, selectedMetric, officialOnly)
      .then((res) => {
        if (!cancelled) setObservations(res.observations);
      })
      .catch(() => {
        if (!cancelled) setObservations([]);
      })
      .finally(() => {
        if (!cancelled) setObsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [tab, record, selectedMetric, officialOnly]);

  useEffect(() => {
    if (tab !== 'relations' || !record) return;
    let cancelled = false;
    setRelLoading(true);
    fetchRelations(record.id, 'both', 2, officialOnly)
      .then((res) => {
        if (!cancelled) setRelations(res);
      })
      .catch(() => {
        if (!cancelled) setRelations(null);
      })
      .finally(() => {
        if (!cancelled) setRelLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [tab, record, officialOnly]);

  if (!featureId) {
    return (
      <section className="panel" id="inspector-panel">
        <h2>{t.selectedFeature}</h2>
        <p className="muted small">{t.clickPrompt}</p>
      </section>
    );
  }

  const deepUrl = record?.source_url || source?.url || null;
  const statusBadge = record?.status || source?.status || 'secondary';
  const displayName = lang === 'hy' && record?.name_hy ? record.name_hy : record?.name;
  const secondaryName = lang === 'hy' ? record?.name : record?.name_hy;

  return (
    <section className="panel" id="inspector-panel">
      <div className="inspector-header">
        <h2>{t.selectedFeature}</h2>
        {record && (
          <div style={{ display: 'flex', gap: 4 }}>
            <button
              id="dossier-export-btn"
              type="button"
              className="mini-btn"
              disabled={dossierBusy}
              onClick={() => void handleDownloadDossier()}
              title="Export complete regulatory dossier with citations & flow links"
            >
              {dossierBusy ? '…' : 'Dossier ↓'}
            </button>
            {(record.bbox || record.centroid) && (
              <button
                type="button"
                className="mini-btn"
                onClick={() => onZoomToFeature(record.bbox, record.centroid)}
              >
                Zoom
              </button>
            )}
          </div>
        )}
      </div>

      {loading && <p className="muted small">Loading…</p>}
      {error && <p className="error small">{error}</p>}

      {record && !loading && (
        <>
          <div className="feature-title">
            <strong>{displayName}</strong>
            {secondaryName && secondaryName !== displayName && (
              <div className="muted small">{secondaryName}</div>
            )}
          </div>

          <div className="badge-row">
            <span className={`badge badge-${statusBadge}`}>{statusBadge}</span>
            <span className="badge badge-neutral">{record.layer}</span>
            {record.relation_count !== undefined && record.relation_count > 0 && (
              <span className="badge badge-rel">{record.relation_count} rels</span>
            )}
          </div>

          <div className="tab-row" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'details'}
              className={tab === 'details' ? 'tab-btn active' : 'tab-btn'}
              onClick={() => setTab('details')}
            >
              {t.tabDetails}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'chart'}
              className={tab === 'chart' ? 'tab-btn active' : 'tab-btn'}
              disabled={record.available_metrics.length === 0}
              onClick={() => setTab('chart')}
            >
              {t.tabChart} ({record.available_metrics.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'relations'}
              className={tab === 'relations' ? 'tab-btn active' : 'tab-btn'}
              onClick={() => setTab('relations')}
            >
              {t.tabRelations}
            </button>
          </div>

          {tab === 'details' && (
            <div className="inspector-body">
              {deepUrl && (
                <div className="source-verify-box">
                  <a
                    href={deepUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="verify-link"
                  >
                    {t.verifySource}
                  </a>
                  {source && (
                    <div className="muted small">
                      {source.organization} · {source.name}
                    </div>
                  )}
                  {record.document_ref && (
                    <div className="muted small">Ref: {record.document_ref}</div>
                  )}
                </div>
              )}

              {record.layer === 'residential_permits' && (
                <div className="provenance-notice">
                  <strong>SNiP 2.04.02-84 Norm Estimate (Not Metered):</strong>{' '}
                  Water demand is calculated at 200 L/person/day from planned residential scale.
                  Actual Veolia Djur consumption is not publicly metered per building.
                </div>
              )}

              {record.layer === 'permit_locations' && (
                <div className="provenance-notice">
                  <strong>Permit Holder Candidate:</strong> OpenStreetMap match for the company
                  name on the permit, not a verified intake or well coordinate.
                </div>
              )}

              <table className="props">
                <tbody>
                  {record.area_km2 !== undefined && (
                    <tr>
                      <th>Area</th>
                      <td>{record.area_km2.toFixed(2)} km²</td>
                    </tr>
                  )}
                  {record.length_km !== undefined && (
                    <tr>
                      <th>Length</th>
                      <td>{record.length_km.toFixed(2)} km</td>
                    </tr>
                  )}
                  {Object.entries(record.properties)
                    .filter(([k, v]) => !SKIP_PROPS.has(k) && v !== null && v !== '')
                    .slice(0, 16)
                    .map(([key, value]) => (
                      <tr key={key}>
                        <th>{key.replace(/_/g, ' ')}</th>
                        <td>
                          {typeof value === 'number'
                            ? value.toLocaleString(undefined, { maximumFractionDigits: 3 })
                            : String(value)}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}

          {tab === 'chart' && (
            <div className="inspector-body">
              {record.available_metrics.length > 1 && (
                <select
                  className="metric-select"
                  value={selectedMetric}
                  onChange={(e) => setSelectedMetric(e.target.value)}
                >
                  {record.available_metrics.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              )}
              {obsLoading ? (
                <p className="muted small">Loading series…</p>
              ) : (
                <div
                  dangerouslySetInnerHTML={{
                    __html: renderChart(
                      observations,
                      selectedMetric,
                      observations[0]?.unit || '',
                    ),
                  }}
                />
              )}
            </div>
          )}

          {tab === 'relations' && (
            <div className="inspector-body">
              {relLoading && <p className="muted small">Loading flow & relations…</p>}
              {!relLoading && relations && relations.edge_count === 0 && (
                <p className="muted small">{t.noRelations}</p>
              )}
              {!relLoading && relations && relations.edge_count > 0 && (
                <>
                  <button
                    type="button"
                    className="full-btn"
                    onClick={() => onHighlightConnected(relations.connected_feature_ids)}
                  >
                    {t.highlightConnected} ({relations.connected_entity_count})
                  </button>

                  {(['outgoing', 'incoming'] as const).map((dir) => {
                    const edges = relations.edges.filter((e) => e.traversal_direction === dir);
                    if (!edges.length) return null;
                    return (
                      <div key={dir} className="rel-group">
                        <h4>{dir === 'outgoing' ? t.outgoing : t.incoming}</h4>
                        <ul className="rel-list">
                          {edges.slice(0, 18).map((edge) => {
                            const targetId =
                              dir === 'outgoing' ? edge.to_entity_id : edge.from_entity_id;
                            const targetName =
                              dir === 'outgoing' ? edge.to_name : edge.from_name;
                            return (
                              <li key={`${edge.id}-${dir}`}>
                                <span className="rel-type">{edge.relation_type}</span>{' '}
                                <button
                                  type="button"
                                  className="link-button"
                                  onClick={() => onSelectFeature(targetId)}
                                >
                                  {targetName}
                                </button>
                                <div className="muted tiny">
                                  hop {edge.hop} · {edge.link_method}
                                  {edge.quantity !== null && edge.unit
                                    ? ` · ${edge.quantity} ${edge.unit}`
                                    : ''}
                                  {edge.notes ? ` — ${edge.notes}` : ''}
                                </div>
                              </li>
                            );
                          })}
                        </ul>
                      </div>
                    );
                  })}
                </>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
};
