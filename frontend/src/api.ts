import type {
  AgentResponse,
  DemoQuestion,
  EntityDossierResponse,
  EntityRelationsResponse,
  FeatureDetailRecord,
  HealthResponse,
  LayerMeta,
  LayerName,
  MapContext,
  Observation,
  PermitImpactResponse,
  SearchHit,
  Source,
  WaterLedgerResponse,
  WaterLossesResponse,
} from './types';

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = body.detail || body.error || detail;
    } catch {
      // ignore
    }
    throw new Error(`${response.status}: ${detail}`);
  }
  return response.json() as Promise<T>;
}

export const fetchHealth = (): Promise<HealthResponse> => getJson('/api/health');

export const fetchLayers = (): Promise<{ layers: LayerMeta[] }> => getJson('/api/layers');

export const fetchLayer = (
  layer: LayerName,
  officialOnly = false,
): Promise<GeoJSON.FeatureCollection> =>
  getJson(`/api/layers/${encodeURIComponent(layer)}?official_only=${officialOnly ? 'true' : 'false'}`);

export const fetchSources = (): Promise<{ sources: Source[] }> => getJson('/api/sources');

export const fetchDemo = (): Promise<{ region: GeoJSON.Geometry; questions: DemoQuestion[] }> =>
  getJson('/api/demo');

export const fetchFeature = (
  featureId: string,
): Promise<{ features: FeatureDetailRecord[]; sources: Record<string, Source> }> =>
  getJson(`/api/features/${encodeURIComponent(featureId)}`);

export const fetchObservations = (
  featureId: string,
  metric?: string,
  officialOnly = false,
): Promise<{ observations: Observation[]; count: number; missing_values: number }> => {
  const params = new URLSearchParams();
  if (metric) params.set('metric', metric);
  if (officialOnly) params.set('official_only', 'true');
  return getJson(`/api/features/${encodeURIComponent(featureId)}/observations?${params}`);
};

export const fetchRelations = (
  featureId: string,
  direction = 'both',
  maxDepth = 2,
  officialOnly = false,
): Promise<EntityRelationsResponse> => {
  const params = new URLSearchParams({
    direction,
    max_depth: String(maxDepth),
    official_only: officialOnly ? 'true' : 'false',
  });
  return getJson(`/api/features/${encodeURIComponent(featureId)}/relations?${params}`);
};

export const searchEntities = (
  q: string,
  officialOnly = false,
  limit = 20,
): Promise<{ query: string; count: number; returned: number; results: SearchHit[] }> => {
  const params = new URLSearchParams({
    q,
    official_only: officialOnly ? 'true' : 'false',
    limit: String(limit),
  });
  return getJson(`/api/search?${params}`);
};

export const fetchWaterLosses = (year = 2023): Promise<WaterLossesResponse> =>
  getJson(`/api/water-losses?year=${year}`);

export const fetchWaterLedger = (
  year = 2023,
  targetLossPct = 25,
): Promise<WaterLedgerResponse> =>
  getJson(`/api/water-ledger?year=${year}&target_loss_pct=${targetLossPct}`);

export const waterLedgerCsvUrl = (year = 2023, targetLossPct = 25): string =>
  `/api/water-ledger?year=${year}&target_loss_pct=${targetLossPct}&format=csv`;

export const simulatePermitImpact = (payload: {
  district: string;
  apartments?: number;
  planned_residents?: number;
  commercial_factor?: number;
}): Promise<PermitImpactResponse> =>
  getJson('/api/simulate/permit-impact', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });

export const fetchEntityDossier = (
  featureId: string,
  officialOnly = false,
): Promise<EntityDossierResponse> =>
  getJson(
    `/api/features/${encodeURIComponent(featureId)}/dossier?official_only=${
      officialOnly ? 'true' : 'false'
    }`,
  );

export const exportLayerUrl = (
  layer: LayerName,
  format: 'csv' | 'geojson',
  officialOnly = false,
): string =>
  `/api/export/${encodeURIComponent(layer)}?format=${format}&official_only=${officialOnly ? 'true' : 'false'}`;

export async function ask(
  question: string,
  context: MapContext,
  officialOnly = false,
): Promise<AgentResponse> {
  const data = await getJson<AgentResponse & { error?: string }>('/api/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, context, official_only: officialOnly }),
  });
  if (data.error) {
    throw new Error(data.error);
  }
  return data;
}
