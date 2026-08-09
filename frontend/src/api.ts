import type {
  AgentResponse, DemoQuestion, LayerName, MapContext, Observation, Source,
  WaterBalanceScenario,
} from './types';

async function get<T>(path: string): Promise<T> {
  const response = await fetch(path);
  if (!response.ok) {
    throw new Error(`${path} failed: ${response.status} ${await response.text()}`);
  }
  return response.json() as Promise<T>;
}

export interface Health {
  status: string;
  data: {
    features: number;
    by_layer: Record<string, number>;
    observations: number;
    observations_by_status?: Record<string, number>;
    permits?: number;
    sources: number;
    metrics: string[];
    time_range: { start: string | null; end: string | null };
  };
  agent: { configured: boolean; model: string; base_url: string };
  data_root: string;
}

export const fetchHealth = () => get<Health>('/api/health');

export const fetchLayer = (layer: LayerName) =>
  get<GeoJSON.FeatureCollection>(`/api/layers/${layer}`);

export const fetchSources = () => get<{ sources: Source[] }>('/api/sources');

export const fetchDemo = () =>
  get<{ region: GeoJSON.Geometry; questions: DemoQuestion[] }>('/api/demo');

export const fetchObservations = (featureId: string, metric: string) =>
  get<{ observations: Observation[]; missing_values: number; count: number }>(
    `/api/features/${encodeURIComponent(featureId)}/observations?metric=${encodeURIComponent(metric)}`,
  );

export const fetchFeature = (featureId: string) =>
  get<{ features: Array<Record<string, unknown>>; sources: Record<string, Source> }>(
    `/api/features/${encodeURIComponent(featureId)}`,
  );

export async function ask(question: string, context: MapContext): Promise<AgentResponse> {
  const response = await fetch('/api/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, context }),
  });
  if (!response.ok) {
    let detail = await response.text();
    try {
      detail = (JSON.parse(detail) as { detail?: string }).detail ?? detail;
    } catch {
      /* keep the raw body */
    }
    throw new Error(detail);
  }
  return response.json() as Promise<AgentResponse>;
}

export const fetchWaterBalance = (year = 2023) =>
  get<WaterBalanceScenario>(`/api/scenario/water-balance?year=${year}`);
