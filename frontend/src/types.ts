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
  | 'settlements'
  | 'permit_locations';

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

export type AnswerStatus = 'answered' | 'partial' | 'unavailable';

export interface NumericClaim {
  fact_id: string;
  operation_id: string;
  tool: string;
  statement: string;
  entity_id: string | null;
  metric: string;
  statistic: string;
  value: number;
  unit: string;
  date: string | null;
  period_start: string | null;
  period_end: string | null;
  record_ids: string[];
  source_ids: string[];
}

export interface DataGap {
  requested_data: string;
  reason: string;
}

export interface OperationRecord {
  id: string;
  tool: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>;
  facts: Array<Omit<NumericClaim, 'statement'>>;
  elapsed_ms: number;
}

export interface GroundingSummary {
  submitted_claims: number;
  validated_claims: number;
  rejected_claims: number;
  unclaimed_numbers: string[];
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
  answer_status: AnswerStatus;
  answer: string;
  claims: NumericClaim[];
  data_gaps: DataGap[];
  evidence: Evidence[];
  limitations: string[];
  operations: string[];
  operation_records: OperationRecord[];
  grounding: GroundingSummary;
  map_actions: MapAction[];
  sources: Source[];
  region: { origin: string; label: string };
  warnings: string[];
  model: string;
  tool_call_count: number;
  latency_ms: number;
  model_usage: Record<string, number>;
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

export interface ScenarioMarz {
  feature_id: string;
  name: string;
  rainfall_mm: number | null;
  supply_mcm: number | null;
  population: number;
  demand_mcm: number | null;
  agriculture_share_pct: number | null;
  transit_loss_pct: number | null;
  demand_supply_ratio: number | null;
  stress_index: number | null;
}

export interface WaterBalanceScenario {
  scenario: string;
  status: string;
  year: number;
  headline: string;
  limitations: string[];
  marzes: ScenarioMarz[];
}
