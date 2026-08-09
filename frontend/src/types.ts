export type LayerName =
  | 'admin'
  | 'rivers'
  | 'lakes'
  | 'reservoirs'
  | 'stations'
  | 'reaches'
  | 'gauges'
  | 'groundwater'
  | 'utilities'
  | 'districts'
  | 'settlements';

export interface Viewport {
  west: number;
  south: number;
  east: number;
  north: number;
}

export interface MapContext {
  region: GeoJSON.Geometry | null;
  selected_feature_ids: string[];
  viewport: Viewport | null;
  visible_layers: LayerName[];
  filters: Record<string, unknown>;
  time_range: { start: string | null; end: string | null } | null;
}

export interface Evidence {
  statement: string;
  feature_ids: string[];
  source_ids: string[];
}

export interface Source {
  id: string;
  name: string;
  organization: string;
  url: string;
  retrieved_at: string;
  status: 'official' | 'secondary' | 'derived' | 'simulated';
  license: string | null;
  notes: string | null;
}

export type MapAction =
  | { action: 'highlight_features'; feature_ids: string[]; label?: string | null }
  | { action: 'fit_bounds'; bbox: [number, number, number, number]; feature_ids: string[] }
  | { action: 'set_layer_visibility'; layer: LayerName; visible: boolean }
  | { action: 'add_result_layer'; name: string; geojson: GeoJSON.FeatureCollection; feature_ids: string[] }
  | { action: 'open_feature'; feature_id: string }
  | { action: 'open_chart'; feature_ids: string[]; metric: string };

export interface AgentResponse {
  answer: string;
  evidence: Evidence[];
  limitations: string[];
  operations: string[];
  map_actions: MapAction[];
  sources: Source[];
  region: { origin: string; label: string };
  warnings: string[];
  model: string;
  tool_call_count: number;
}

export interface Observation {
  timestamp: string;
  metric: string;
  value: number | null;
  unit: string;
  status: string;
  source_id: string;
}

export interface DemoQuestion {
  id: string;
  question: string;
  expects: Record<string, unknown>;
}
