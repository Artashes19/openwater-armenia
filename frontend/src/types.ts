export type LayerName =
  | 'admin'
  | 'districts'
  | 'residential_permits'
  | 'groundwater'
  | 'reaches'
  | 'rivers'
  | 'lakes'
  | 'reservoirs'
  | 'utilities'
  | 'stations'
  | 'gauges'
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
  trust_tier?: string;
  license: string | null;
  redistributable?: boolean;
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
  analysis_and_hypotheses?: string[];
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

export interface LayerMeta {
  name: LayerName;
  feature_count: number;
  official_count: number;
  kinds: string[];
  source_ids: string[];
  redistributable: boolean;
  mvt_available: boolean;
}

export interface FeatureDetailRecord {
  id: string;
  name: string;
  name_hy?: string | null;
  layer: LayerName;
  kind: string;
  source_id: string;
  status?: string;
  trust_tier?: string;
  source_url?: string | null;
  document_ref?: string | null;
  retrieved_at?: string | null;
  relation_count?: number;
  length_km?: number;
  area_km2?: number;
  centroid?: [number, number];
  bbox?: [number, number, number, number];
  available_metrics: string[];
  observation_count: number;
  properties: Record<string, unknown>;
}

export interface RelationEdge {
  id: string;
  hop: number;
  traversal_direction: 'outgoing' | 'incoming';
  from_entity_id: string;
  from_name: string;
  from_layer: string | null;
  to_entity_id: string;
  to_name: string;
  to_layer: string | null;
  relation_type: string;
  link_method: string;
  confidence: number;
  quantity: number | null;
  share_pct: number | null;
  unit: string | null;
  period: string | null;
  notes: string | null;
  source_id: string;
  source_url: string | null;
}

export interface EntityRelationsResponse {
  entity: {
    id: string;
    name: string;
    name_hy: string | null;
    layer: LayerName;
    source_id: string;
    source_url: string | null;
  };
  edge_count: number;
  connected_entity_count: number;
  connected_feature_ids: string[];
  edges: RelationEdge[];
  source_ids: string[];
  caveats: string[];
}

export interface SearchHit {
  id: string;
  name: string;
  name_hy: string | null;
  layer: LayerName;
  kind: string;
  status: string;
  trust_tier: string;
  source_id: string;
  source_url: string | null;
  centroid: [number, number] | null;
  bbox: [number, number, number, number] | null;
}

export interface WaterLossMarz {
  feature_id: string;
  name: string;
  name_hy: string | null;
  year: number;
  water_abstraction_mcm: number | null;
  water_consumption_mcm: number | null;
  water_transit_loss_mcm: number | null;
  water_transit_loss_pct: number | null;
  water_use_drinking_mcm: number | null;
  water_use_agriculture_mcm: number | null;
  stress_tier: string;
}

export interface YerevanDistrictStress {
  feature_id: string;
  name_en: string;
  name_hy: string;
  cutoff_risk_level: 'high' | 'elevated' | 'moderate' | 'low';
  scheduled_2026_restriction: string | null;
  cutoff_driver: string | null;
  residential_developments_count: number;
  residential_apartments_est: number;
  residential_residents_est: number;
  residential_demand_norm_m3_year: number;
  residential_demand_norm_mcm_year: number;
  residential_demand_norm_l_s: number;
  cadastre_permit_rows: number;
  cadastre_permitted_abstraction_m3_year: number;
  sewerage_service_gap_polygons: number;
  notable_developments: string[];
}

export interface WaterLossesResponse {
  year: number;
  national_summary: {
    total_marz_abstraction_mcm: number;
    total_marz_transit_loss_mcm: number;
    marz_reported_transit_loss_pct: number | null;
    veolia_system_nrw_context_pct: number;
    highest_loss_marz: string | null;
    highest_loss_marz_pct: number | null;
    highest_abstraction_marz: string | null;
    highest_residential_demand_district: string | null;
  };
  marzes: WaterLossMarz[];
  yerevan_districts: YerevanDistrictStress[];
  limitations: string[];
}

export interface HealthResponse {
  status: string;
  data: {
    backend: string;
    features: number;
    by_layer: Record<string, number>;
    observations: number;
    observations_by_status?: Record<string, number>;
    permits: number;
    residential_developments: number;
    relations: number;
    sources: number;
    metrics: string[];
    time_range: { start: string | null; end: string | null };
  };
  agent: {
    configured: boolean;
    model: string;
    base_url: string;
    rate_limit_per_min?: number;
  };
  database?: {
    mode: string;
    postgis_configured: boolean;
  };
}

export interface WaterLedgerResponse {
  generated_at: string;
  year: number;
  target_loss_pct: number;
  national_balance_history: Array<{
    year: number;
    water_abstraction_mcm?: number;
    water_consumption_mcm?: number;
    water_transit_loss_mcm?: number;
    water_transit_loss_pct?: number;
  }>;
  sevan_compliance: {
    entity_id: string;
    latest_level_m?: number;
    latest_level_m_date?: string;
    required_level_m?: number;
    legal_compliance_gap_m?: number;
    latest_tunnel_inflow_mcm?: number;
    latest_release_mcm?: number;
  };
  national_summary: WaterLossesResponse['national_summary'] & {
    total_recoverable_at_target_mcm: number;
    target_loss_pct: number;
    total_mapped_developments: number;
    total_mapped_residential_demand_mcm_year: number;
    share_of_yerevan_2023_drinking_pct: number;
  };
  marz_ledger: Array<WaterLossMarz & { recoverable_at_target_mcm: number }>;
  yerevan_districts: Array<
    YerevanDistrictStress & {
      primary_supply_sources: Array<{ entity_id: string; name: string; notes: string | null }>;
    }
  >;
  greater_yerevan_kotayk_ring: {
    developments_count: number;
    apartments_est: number;
    residents_est: number;
    demand_norm_mcm_year: number;
    notable_developments: string[];
  };
  limitations: string[];
}

export interface PermitImpactResponse {
  operation: string;
  district: {
    feature_id: string;
    name_en: string;
    name_hy: string;
    cutoff_risk_level: string;
    scheduled_2026_restriction: string | null;
    cutoff_driver: string | null;
    primary_supply_sources: Array<{ entity_id: string; name: string; notes: string | null }>;
    sewerage_service_gap_polygons: number;
  };
  proposed_project: {
    apartments: number;
    planned_residents: number;
    commercial_factor: number;
    water_demand_norm_m3_year: number;
    water_demand_norm_mcm_year: number;
    water_demand_norm_l_s: number;
    peak_hour_demand_l_s: number;
    share_of_yerevan_2023_drinking_pct: number;
  };
  district_cumulative: {
    existing_2020_2026_developments: number;
    existing_demand_norm_m3_year: number;
    existing_demand_norm_mcm_year: number;
    post_permit_demand_norm_m3_year: number;
    post_permit_demand_norm_mcm_year: number;
    post_permit_share_of_yerevan_drinking_pct: number;
  };
  advisory: {
    level: 'high_stress_upgrade_required' | 'elevated_review_required' | 'moderate_monitoring';
    summary: string;
  };
  caveats: string[];
}

export interface EntityDossierResponse {
  dossier_version: string;
  generated_at: string;
  official_only: boolean;
  entity: FeatureDetailRecord & {
    redistributable: boolean;
    license: string | null;
  };
  geometry_summary: {
    geometry_type: string | null;
    centroid: [number, number] | null;
    bbox: [number, number, number, number] | null;
    area_km2?: number;
    length_km?: number;
  };
  latest_observations: Array<{
    metric: string;
    latest_value: number;
    unit: string;
    latest_date: string;
    record_count: number;
    status: string;
    source_id: string;
  }>;
  relations_summary: {
    edge_count: number;
    connected_entity_count: number;
    by_relation_type: Record<string, number>;
    connected_feature_ids: string[];
    edges: RelationEdge[];
  };
  sources: Source[];
  caveats: string[];
}
