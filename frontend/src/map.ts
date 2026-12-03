import maplibregl, { Map as MapLibreMap, type StyleSpecification } from 'maplibre-gl';
import { fetchLayer } from './api';
import type { LayerName } from './types';

export const LAYER_ORDER: LayerName[] = [
  'admin',
  'districts',
  'residential_permits',
  'groundwater',
  'reaches',
  'rivers',
  'lakes',
  'reservoirs',
  'utilities',
  'settlements',
  'stations',
  'gauges',
  'permit_locations',
];

export const LAYER_LABELS: Record<LayerName, string> = {
  admin: 'Administrative areas',
  districts: 'Yerevan districts',
  residential_permits: 'Residential developments (2020–2026)',
  groundwater: 'Groundwater & aquifers',
  reaches: 'Flow network (by discharge)',
  rivers: 'Rivers',
  lakes: 'Lakes & ponds',
  reservoirs: 'Reservoirs',
  utilities: 'Water infrastructure (Yerevan)',
  stations: 'Climate reference points',
  gauges: 'Weather stations (measured)',
  settlements: 'Towns & villages',
  permit_locations: 'Permit holder candidates (not intakes)',
};

export const LAYER_COLORS: Record<LayerName, string> = {
  admin: '#37485f',
  districts: '#7c3aed',
  residential_permits: '#dc2626',
  groundwater: '#9a7b4f',
  reaches: '#0369a1',
  rivers: '#1d4ed8',
  lakes: '#1e40af',
  reservoirs: '#0f766e',
  utilities: '#be123c',
  stations: '#c2410c',
  gauges: '#a16207',
  settlements: '#4b5563',
  permit_locations: '#e11d48',
};

export const DEFAULT_HIDDEN: LayerName[] = [
  'reaches',
  'groundwater',
  'utilities',
  'districts',
  'permit_locations',
];

export const ARMENIA_BOUNDS: [number, number, number, number] = [43.4, 38.8, 46.7, 41.4];
export const YEREVAN_BOUNDS: [number, number, number, number] = [44.36, 40.08, 44.62, 40.25];

const BASEMAP_SOURCE = 'osm-raster';

// Clean self-contained cartographic style without `glyphs` and without eager
// third-party tile requests so the map loads cleanly offline or behind proxies.
// Users on open networks can enable the OSM raster basemap with one click.
const BASE_STYLE: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [
    { id: 'background', type: 'background', paint: { 'background-color': '#eaf0f6' } },
  ],
};

function flowArrowImage(size = 24): ImageData {
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d')!;
  ctx.fillStyle = '#ffffff';
  ctx.strokeStyle = '#0b2f4a';
  ctx.lineWidth = size * 0.11;
  ctx.lineJoin = 'round';
  ctx.beginPath();
  ctx.moveTo(size * 0.16, size * 0.18);
  ctx.lineTo(size * 0.88, size * 0.5);
  ctx.lineTo(size * 0.16, size * 0.82);
  ctx.lineTo(size * 0.34, size * 0.5);
  ctx.closePath();
  ctx.fill();
  ctx.stroke();
  return ctx.getImageData(0, 0, size, size);
}

export interface MapHandles {
  map: MapLibreMap;
  setLayerVisible(layer: LayerName, visible: boolean): void;
  isLayerVisible(layer: LayerName): boolean;
  visibleLayers(): LayerName[];
  setOfficialOnly(enabled: boolean): Promise<void>;
  setRegion(geometry: GeoJSON.Geometry | null): void;
  setHighlight(featureIds: string[]): void;
  setResultLayer(name: string, collection: GeoJSON.FeatureCollection | null): void;
  fitBounds(bbox: [number, number, number, number]): void;
  resetView(): void;
  setBasemap(enabled: boolean): void;
  setWaterLossOverlay(byMarzId: Record<string, number> | null): void;
  setDistrictCutoffOverlay(byDistrictId: Record<string, string> | null): Promise<void>;
  viewport(): { west: number; south: number; east: number; north: number };
  featureById(id: string): GeoJSON.Feature | undefined;
}

export async function createMap(
  container: HTMLElement,
  onFeatureClick: (featureId: string) => void,
): Promise<MapHandles> {
  const map = new maplibregl.Map({
    container,
    style: BASE_STYLE,
    bounds: ARMENIA_BOUNDS,
    fitBoundsOptions: { padding: 36 },
    attributionControl: false,
  });

  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
  map.addControl(
    new maplibregl.AttributionControl({
      customAttribution:
        'Armstat · RA Water Committee / PSRC · Yerevan Municipality · '
        + 'HydroSHEDS/HydroRIVERS · OpenStreetMap (ODbL) · geoBoundaries (CC BY) · '
        + 'NOAA GHCN · CHIRPS/WFP · UNEP/GRID-Geneva · ERA5-Land/GloFAS',
    }),
    'bottom-right',
  );
  map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');

  await new Promise<void>((resolve) => map.on('load', () => resolve()));

  let officialOnlyMode = false;
  const collections = new Map<LayerName, GeoJSON.FeatureCollection>();
  const featureIndex = new Map<string, GeoJSON.Feature>();
  const visible = new Set<LayerName>(
    LAYER_ORDER.filter((layer) => !DEFAULT_HIDDEN.includes(layer)),
  );

  const empty: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] };

  const indexCollection = (layer: LayerName, collection: GeoJSON.FeatureCollection) => {
    collections.set(layer, collection);
    for (const feature of collection.features) {
      const id = (feature.properties as { id?: string } | null)?.id;
      if (id) featureIndex.set(id, feature);
    }
  };

  const eager = LAYER_ORDER.filter((layer) => !DEFAULT_HIDDEN.includes(layer));
  const loaded = await Promise.all(eager.map((layer) => fetchLayer(layer, officialOnlyMode)));
  eager.forEach((layer, index) => indexCollection(layer, loaded[index]));

  const pending = new Map<LayerName, Promise<void>>();
  const ensureLoaded = (layer: LayerName, forceReload = false): Promise<void> => {
    if (!forceReload && collections.has(layer)) return Promise.resolve();
    let inflight = pending.get(layer);
    if (!inflight || forceReload) {
      inflight = fetchLayer(layer, officialOnlyMode)
        .then((collection) => {
          indexCollection(layer, collection);
          const source = map.getSource(layer) as maplibregl.GeoJSONSource | undefined;
          source?.setData(collection);
          pending.delete(layer);
        })
        .catch((error) => {
          pending.delete(layer);
          throw error;
        });
      pending.set(layer, inflight);
    }
    return inflight;
  };

  LAYER_ORDER.forEach((layer) => {
    map.addSource(layer, {
      type: 'geojson',
      data: collections.get(layer) ?? empty,
      generateId: true,
    });
  });

  map.addSource('region', { type: 'geojson', data: empty });
  map.addSource('highlight', { type: 'geojson', data: empty });
  map.addSource('result', { type: 'geojson', data: empty });

  if (!map.hasImage('flow-arrow')) {
    map.addImage('flow-arrow', flowArrowImage(), { pixelRatio: 2 });
  }

  addDataLayers(map);
  addOverlayLayers(map);

  const interactive = [
    'residential-permits-circle',
    'permit-locations-circle',
    'gauges-circle',
    'stations-circle',
    'settlements-circle',
    'utilities-circle',
    'utilities-line',
    'utilities-fill',
    'reservoirs-fill',
    'lakes-fill',
    'rivers-line',
    'reaches-line',
    'groundwater-line',
    'groundwater-fill',
    'districts-fill',
    'admin-fill',
  ];

  map.on('click', (event) => {
    const hits = map.queryRenderedFeatures(event.point, { layers: interactive });
    if (!hits.length) return;
    const id = (hits[0].properties as { id?: string } | null)?.id;
    if (id) onFeatureClick(id);
  });

  const hoverPopup = new maplibregl.Popup({
    closeButton: false,
    closeOnClick: false,
    offset: 12,
    maxWidth: '280px',
  });

  map.on('mousemove', (event) => {
    const hits = map.queryRenderedFeatures(event.point, { layers: interactive });
    map.getCanvas().style.cursor = hits.length ? 'pointer' : '';
    if (!hits.length) {
      hoverPopup.remove();
      return;
    }
    const props = (hits[0].properties ?? {}) as Record<string, unknown>;
    const title = String(props.name || props.id || '');
    if (!title) {
      hoverPopup.remove();
      return;
    }
    const extra: string[] = [];
    if (props.water_demand_norm_m3_year) {
      const mcm = Number(props.water_demand_norm_m3_year) / 1e6;
      extra.push(`${mcm.toFixed(3)} mln m³/yr (SNiP norm)`);
    }
    if (props.cutoff_risk_level) {
      extra.push(`Risk: ${String(props.cutoff_risk_level).toUpperCase()}`);
    } else if (props.discharge_avg_m3s) {
      extra.push(`${Number(props.discharge_avg_m3s).toFixed(2)} m³/s avg`);
    } else if (props.layer) {
      extra.push(String(props.layer));
    }
    const safeTitle = title.replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const safeExtra = extra.join(' · ').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    hoverPopup
      .setLngLat(event.lngLat)
      .setHTML(`<div class="map-hover-tip"><strong>${safeTitle}</strong>${safeExtra ? `<div class="muted tiny">${safeExtra}</div>` : ''}</div>`)
      .addTo(map);
  });

  map.on('mouseleave', 'admin-fill', () => {
    hoverPopup.remove();
  });

  const setData = (source: string, data: GeoJSON.FeatureCollection | GeoJSON.Feature) => {
    (map.getSource(source) as maplibregl.GeoJSONSource).setData(data);
  };

  let lastWaterLossState: Record<string, number> | null = null;
  let lastDistrictCutoffState: Record<string, string> | null = null;

  const applyWaterLossState = (byMarzId: Record<string, number> | null) => {
    const on = byMarzId !== null;
    for (const id of ['water-loss-fill', 'water-loss-outline']) {
      if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
    }
    const collection = collections.get('admin');
    if (!collection) return;
    collection.features.forEach((feature, index) => {
      const key = (feature.properties as { id?: string } | null)?.id;
      const value = on && key && byMarzId[key] !== undefined ? byMarzId[key] : -1;
      map.setFeatureState({ source: 'admin', id: index }, { loss_pct: value });
    });
  };

  const applyDistrictCutoffState = (byDistrictId: Record<string, string> | null) => {
    const on = byDistrictId !== null;
    for (const id of ['district-risk-fill', 'district-risk-outline']) {
      if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
    }
    const collection = collections.get('districts');
    if (!collection) return;
    const rankMap: Record<string, number> = { low: 1, moderate: 2, elevated: 3, high: 4 };
    collection.features.forEach((feature, index) => {
      const key = (feature.properties as { id?: string } | null)?.id;
      const riskLevel = on && key ? byDistrictId[key] : undefined;
      map.setFeatureState(
        { source: 'districts', id: index },
        { risk_rank: riskLevel ? (rankMap[riskLevel] ?? 0) : 0 },
      );
    });
  };

  return {
    map,

    setLayerVisible(layer, isVisible) {
      if (isVisible) visible.add(layer);
      else visible.delete(layer);
      if (isVisible) void ensureLoaded(layer);
      for (const id of layerIdsFor(layer)) {
        if (map.getLayer(id)) {
          map.setLayoutProperty(id, 'visibility', isVisible ? 'visible' : 'none');
        }
      }
    },

    isLayerVisible: (layer) => visible.has(layer),
    visibleLayers: () => LAYER_ORDER.filter((layer) => visible.has(layer)),

    async setOfficialOnly(enabled) {
      officialOnlyMode = enabled;
      const loadedLayers = [...collections.keys()];
      collections.clear();
      pending.clear();
      await Promise.all(loadedLayers.map((layer) => ensureLoaded(layer, true)));
      if (lastWaterLossState) applyWaterLossState(lastWaterLossState);
      if (lastDistrictCutoffState) applyDistrictCutoffState(lastDistrictCutoffState);
    },

    setRegion(geometry) {
      setData(
        'region',
        geometry
          ? { type: 'FeatureCollection', features: [{ type: 'Feature', geometry, properties: {} }] }
          : empty,
      );
    },

    setHighlight(featureIds) {
      const collect = () =>
        featureIds
          .map((id) => featureIndex.get(id))
          .filter((f): f is GeoJSON.Feature => Boolean(f));

      const features = collect();
      setData('highlight', { type: 'FeatureCollection', features });

      if (features.length < featureIds.length) {
        const missing = LAYER_ORDER.filter((layer) => !collections.has(layer));
        if (missing.length) {
          void Promise.all(missing.map((layer) => ensureLoaded(layer)))
            .then(() => setData('highlight', { type: 'FeatureCollection', features: collect() }))
            .catch(() => {});
        }
      }
    },

    setResultLayer(_name, collection) {
      setData('result', collection ?? empty);
    },

    fitBounds(bbox) {
      map.fitBounds(bbox, { padding: 72, maxZoom: 13.5, duration: 650 });
    },

    resetView() {
      map.fitBounds(ARMENIA_BOUNDS, { padding: 36, duration: 500 });
    },

    setWaterLossOverlay(byMarzId) {
      lastWaterLossState = byMarzId;
      applyWaterLossState(byMarzId);
    },

    async setDistrictCutoffOverlay(byDistrictId) {
      lastDistrictCutoffState = byDistrictId;
      if (byDistrictId) {
        await ensureLoaded('districts');
        visible.add('districts');
        for (const id of layerIdsFor('districts')) {
          if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', 'visible');
        }
        await ensureLoaded('residential_permits');
        visible.add('residential_permits');
        for (const id of layerIdsFor('residential_permits')) {
          if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', 'visible');
        }
        applyDistrictCutoffState(byDistrictId);
        map.fitBounds(YEREVAN_BOUNDS, { padding: 48, duration: 700 });
      } else {
        applyDistrictCutoffState(null);
      }
    },

    setBasemap(enabled) {
      if (enabled) {
        if (!map.getSource(BASEMAP_SOURCE)) {
          map.addSource(BASEMAP_SOURCE, {
            type: 'raster',
            tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
            tileSize: 256,
            maxzoom: 19,
            attribution: '© OpenStreetMap contributors',
          });
          map.addLayer(
            { id: BASEMAP_SOURCE, type: 'raster', source: BASEMAP_SOURCE },
            'admin-fill',
          );
        } else if (map.getLayer(BASEMAP_SOURCE)) {
          map.setLayoutProperty(BASEMAP_SOURCE, 'visibility', 'visible');
        }
      } else if (map.getLayer(BASEMAP_SOURCE)) {
        map.setLayoutProperty(BASEMAP_SOURCE, 'visibility', 'none');
      }
    },

    viewport() {
      const bounds = map.getBounds();
      return {
        west: bounds.getWest(),
        south: bounds.getSouth(),
        east: bounds.getEast(),
        north: bounds.getNorth(),
      };
    },

    featureById: (id) => featureIndex.get(id),
  };
}

function layerIdsFor(layer: LayerName): string[] {
  switch (layer) {
    case 'admin':
      return ['admin-fill', 'admin-line'];
    case 'districts':
      return ['districts-fill', 'districts-line'];
    case 'residential_permits':
      return ['residential-permits-halo', 'residential-permits-circle'];
    case 'reaches':
      return ['reaches-line', 'reaches-arrow'];
    case 'rivers':
      return ['rivers-line'];
    case 'lakes':
      return ['lakes-fill', 'lakes-line'];
    case 'reservoirs':
      return ['reservoirs-fill', 'reservoirs-line'];
    case 'stations':
      return ['stations-circle'];
    case 'gauges':
      return ['gauges-circle'];
    case 'groundwater':
      return ['groundwater-fill', 'groundwater-line'];
    case 'utilities':
      return ['utilities-fill', 'utilities-area-line', 'utilities-line', 'utilities-circle'];
    case 'settlements':
      return ['settlements-circle'];
    case 'permit_locations':
      return ['permit-locations-circle'];
  }
}

function addDataLayers(map: MapLibreMap): void {
  // Subtle crisp landmass fill so Armenia reads cleanly even without OSM raster tiles.
  map.addLayer({
    id: 'admin-fill',
    type: 'fill',
    source: 'admin',
    filter: ['==', ['get', 'admin_level'], 'marz'],
    paint: { 'fill-color': '#ffffff', 'fill-opacity': 0.85 },
  });

  // Real Armstat 2023 water transit-loss % choropleth per marz (0% to 70%).
  map.addLayer({
    id: 'water-loss-fill',
    type: 'fill',
    source: 'admin',
    layout: { visibility: 'none' },
    filter: ['==', ['get', 'admin_level'], 'marz'],
    paint: {
      'fill-color': [
        'interpolate',
        ['linear'],
        ['coalesce', ['feature-state', 'loss_pct'], -1],
        -1, 'rgba(0,0,0,0)',
        10, '#fef3c7',
        25, '#fdba74',
        38, '#fb923c',
        45, '#ef4444',
        65, '#991b1b',
      ],
      'fill-opacity': [
        'case',
        ['<=', ['coalesce', ['feature-state', 'loss_pct'], -1], -1],
        0,
        0.72,
      ],
    },
  });
  map.addLayer({
    id: 'water-loss-outline',
    type: 'line',
    source: 'admin',
    layout: { visibility: 'none' },
    filter: ['==', ['get', 'admin_level'], 'marz'],
    paint: { 'line-color': '#7f1d1d', 'line-width': 1.5, 'line-opacity': 0.9 },
  });

  map.addLayer({
    id: 'admin-line',
    type: 'line',
    source: 'admin',
    paint: { 'line-color': '#475569', 'line-width': 1.15, 'line-opacity': 0.72 },
  });

  map.addLayer({
    id: 'districts-fill',
    type: 'fill',
    source: 'districts',
    layout: { visibility: 'none' },
    paint: { 'fill-color': LAYER_COLORS.districts, 'fill-opacity': 0.1 },
  });

  // Yerevan district cutoff-risk & residential load choropleth.
  map.addLayer({
    id: 'district-risk-fill',
    type: 'fill',
    source: 'districts',
    layout: { visibility: 'none' },
    paint: {
      'fill-color': [
        'match',
        ['coalesce', ['feature-state', 'risk_rank'], 0],
        4, '#dc2626',
        3, '#f97316',
        2, '#eab308',
        1, '#22c55e',
        'rgba(0,0,0,0)',
      ],
      'fill-opacity': [
        'case',
        ['==', ['coalesce', ['feature-state', 'risk_rank'], 0], 0],
        0,
        0.48,
      ],
    },
  });
  map.addLayer({
    id: 'district-risk-outline',
    type: 'line',
    source: 'districts',
    layout: { visibility: 'none' },
    paint: { 'line-color': '#7c2d12', 'line-width': 2, 'line-opacity': 0.95 },
  });

  map.addLayer({
    id: 'districts-line',
    type: 'line',
    source: 'districts',
    layout: { visibility: 'none' },
    paint: { 'line-color': LAYER_COLORS.districts, 'line-width': 1.2, 'line-opacity': 0.85 },
  });

  map.addLayer({
    id: 'reaches-line',
    type: 'line',
    source: 'reaches',
    layout: { visibility: 'none' },
    paint: {
      'line-color': LAYER_COLORS.reaches,
      'line-width': [
        'interpolate', ['linear'], ['get', 'discharge_avg_m3s'],
        0, 1.2, 1, 2.0, 10, 3.4, 50, 5.2, 100, 7,
      ],
      'line-opacity': 0.9,
    },
  });

  map.addLayer({
    id: 'reaches-arrow',
    type: 'symbol',
    source: 'reaches',
    minzoom: 6.5,
    layout: {
      visibility: 'none',
      'symbol-placement': 'line',
      'symbol-spacing': 70,
      'icon-image': 'flow-arrow',
      'icon-size': ['interpolate', ['linear'], ['zoom'], 7, 0.45, 11, 0.8, 15, 1.1],
      'icon-allow-overlap': false,
      'icon-ignore-placement': false,
      'icon-rotation-alignment': 'map',
      'icon-pitch-alignment': 'map',
    },
  });

  map.addLayer({
    id: 'rivers-line',
    type: 'line',
    source: 'rivers',
    paint: {
      'line-color': LAYER_COLORS.rivers,
      'line-width': ['interpolate', ['linear'], ['zoom'], 6, 1.0, 10, 2.4, 14, 4.2],
      'line-opacity': 0.92,
    },
  });

  map.addLayer({
    id: 'lakes-fill',
    type: 'fill',
    source: 'lakes',
    paint: { 'fill-color': LAYER_COLORS.lakes, 'fill-opacity': 0.78 },
  });
  map.addLayer({
    id: 'lakes-line',
    type: 'line',
    source: 'lakes',
    paint: { 'line-color': '#1e3a8a', 'line-width': 1.1 },
  });

  map.addLayer({
    id: 'reservoirs-fill',
    type: 'fill',
    source: 'reservoirs',
    paint: { 'fill-color': LAYER_COLORS.reservoirs, 'fill-opacity': 0.82 },
  });
  map.addLayer({
    id: 'reservoirs-line',
    type: 'line',
    source: 'reservoirs',
    paint: { 'line-color': '#0f766e', 'line-width': 1.3 },
  });

  map.addLayer({
    id: 'groundwater-fill',
    type: 'fill',
    source: 'groundwater',
    layout: { visibility: 'none' },
    filter: ['==', ['get', 'subtype'], 'shallow_zone'],
    paint: { 'fill-color': '#2f8f6f', 'fill-opacity': 0.4 },
  });
  map.addLayer({
    id: 'groundwater-line',
    type: 'line',
    source: 'groundwater',
    layout: { visibility: 'none' },
    paint: {
      'line-color': [
        'match', ['get', 'subtype'],
        'zone', '#c2410c',
        'shallow_zone', '#2f8f6f',
        '#9a7b4f',
      ],
      'line-width': ['match', ['get', 'subtype'], 'zone', 2.0, 'shallow_zone', 1.0, 0.6],
      'line-opacity': ['match', ['get', 'subtype'], 'zone', 0.95, 'shallow_zone', 0.9, 0.45],
    },
  });

  map.addLayer({
    id: 'utilities-fill',
    type: 'fill',
    source: 'utilities',
    layout: { visibility: 'none' },
    filter: ['in', ['get', 'subtype'],
      ['literal', ['water_land', 'water_source', 'unsewered_area', 'protected_gorge']]],
    paint: {
      'fill-color': [
        'match', ['get', 'subtype'],
        'unsewered_area', '#b91c1c',
        'water_source', '#2563eb',
        'protected_gorge', '#15803d',
        '#0ea5e9',
      ],
      'fill-opacity': 0.14,
    },
  });
  map.addLayer({
    id: 'utilities-area-line',
    type: 'line',
    source: 'utilities',
    layout: { visibility: 'none' },
    filter: ['in', ['get', 'subtype'],
      ['literal', ['water_land', 'water_source', 'unsewered_area', 'protected_gorge']]],
    paint: {
      'line-color': [
        'match', ['get', 'subtype'],
        'unsewered_area', '#b91c1c',
        'water_source', '#2563eb',
        'protected_gorge', '#15803d',
        '#0ea5e9',
      ],
      'line-width': 1.2,
      'line-opacity': 0.85,
      'line-dasharray': [3, 2],
    },
  });
  map.addLayer({
    id: 'utilities-line',
    type: 'line',
    source: 'utilities',
    layout: { visibility: 'none', 'line-cap': 'round', 'line-join': 'round' },
    filter: ['in', ['get', 'subtype'],
      ['literal', ['water_main', 'water_conduit', 'sewer', 'sewer_connected',
        'sewer_unconnected', 'storm_drain', 'irrigation_source']]],
    paint: {
      'line-color': [
        'match', ['get', 'subtype'],
        'water_main', '#1d4ed8',
        'water_conduit', '#0891b2',
        'sewer', '#92400e',
        'sewer_connected', '#65a30d',
        'sewer_unconnected', '#dc2626',
        'storm_drain', '#6b7280',
        '#16a34a',
      ],
      'line-width': ['interpolate', ['linear'], ['zoom'], 9, 1.2, 12, 2.6, 15, 4.5],
      'line-opacity': 0.95,
    },
  });
  map.addLayer({
    id: 'utilities-circle',
    type: 'circle',
    source: 'utilities',
    layout: { visibility: 'none' },
    filter: ['==', ['get', 'subtype'], 'fountain'],
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 2, 14, 4.5],
      'circle-color': LAYER_COLORS.utilities,
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 0.6,
    },
  });

  map.addLayer({
    id: 'settlements-circle',
    type: 'circle',
    source: 'settlements',
    paint: {
      'circle-radius': [
        'interpolate', ['linear'], ['zoom'],
        6, ['match', ['get', 'place'], 'city', 4, 'town', 2.4, 1.0],
        11, ['match', ['get', 'place'], 'city', 7.5, 'town', 5.5, 'village', 3.5, 2.5],
        14, ['match', ['get', 'place'], 'city', 11, 'town', 8, 'village', 6, 4.5],
      ],
      'circle-color': LAYER_COLORS.settlements,
      'circle-opacity': ['interpolate', ['linear'], ['zoom'], 6, 0.45, 10, 0.85],
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 0.8,
    },
  });

  map.addLayer({
    id: 'stations-circle',
    type: 'circle',
    source: 'stations',
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 2.8, 10, 5, 14, 7.5],
      'circle-color': LAYER_COLORS.stations,
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 1,
    },
  });

  map.addLayer({
    id: 'gauges-circle',
    type: 'circle',
    source: 'gauges',
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 3.3, 10, 6, 14, 8.5],
      'circle-color': LAYER_COLORS.gauges,
      'circle-opacity': ['case', ['get', 'active'], 1, 0.4],
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 1.2,
    },
  });

  // 2020-2026 Residential Apartment Developments sized by SNiP water demand
  // and colored by district Veolia cutoff risk level.
  map.addLayer({
    id: 'residential-permits-halo',
    type: 'circle',
    source: 'residential_permits',
    paint: {
      'circle-radius': [
        'interpolate', ['linear'], ['coalesce', ['get', 'water_demand_norm_m3_year'], 20000],
        10000, 7,
        80000, 11,
        250000, 15,
        600000, 19,
        3300000, 26,
      ],
      'circle-color': [
        'match', ['get', 'cutoff_risk_level'],
        'high', 'rgba(220, 38, 38, 0.24)',
        'elevated', 'rgba(234, 88, 12, 0.24)',
        'rgba(202, 138, 4, 0.22)',
      ],
      'circle-stroke-width': 0,
    },
  });
  map.addLayer({
    id: 'residential-permits-circle',
    type: 'circle',
    source: 'residential_permits',
    paint: {
      'circle-radius': [
        'interpolate', ['linear'], ['coalesce', ['get', 'water_demand_norm_m3_year'], 20000],
        10000, 4.5,
        80000, 6.5,
        250000, 8.5,
        600000, 11,
        3300000, 14.5,
      ],
      'circle-color': [
        'match', ['get', 'cutoff_risk_level'],
        'high', '#dc2626',
        'elevated', '#ea580c',
        'moderate', '#ca8a04',
        '#b91c1c',
      ],
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 1.6,
    },
  });

  map.addLayer({
    id: 'permit-locations-circle',
    type: 'circle',
    source: 'permit_locations',
    layout: { visibility: 'none' },
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 4, 12, 7, 15, 10],
      'circle-color': 'rgba(225,29,72,0.18)',
      'circle-stroke-color': LAYER_COLORS.permit_locations,
      'circle-stroke-width': 2,
    },
  });
}

function addOverlayLayers(map: MapLibreMap): void {
  map.addLayer({
    id: 'result-fill',
    type: 'fill',
    source: 'result',
    filter: ['==', ['geometry-type'], 'Polygon'],
    paint: { 'fill-color': '#9333ea', 'fill-opacity': 0.28 },
  });
  map.addLayer({
    id: 'result-line',
    type: 'line',
    source: 'result',
    paint: { 'line-color': '#9333ea', 'line-width': 2.6 },
  });
  map.addLayer({
    id: 'result-circle',
    type: 'circle',
    source: 'result',
    filter: ['==', ['geometry-type'], 'Point'],
    paint: { 'circle-radius': 7, 'circle-color': '#9333ea', 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 },
  });

  map.addLayer({
    id: 'highlight-line',
    type: 'line',
    source: 'highlight',
    paint: { 'line-color': '#f59e0b', 'line-width': 4.5, 'line-opacity': 0.95 },
  });
  map.addLayer({
    id: 'highlight-circle',
    type: 'circle',
    source: 'highlight',
    filter: ['==', ['geometry-type'], 'Point'],
    paint: {
      'circle-radius': 12,
      'circle-color': 'rgba(245,158,11,0.28)',
      'circle-stroke-color': '#d97706',
      'circle-stroke-width': 3,
    },
  });

  map.addLayer({
    id: 'region-fill',
    type: 'fill',
    source: 'region',
    paint: { 'fill-color': '#0d9488', 'fill-opacity': 0.12 },
  });
  map.addLayer({
    id: 'region-line',
    type: 'line',
    source: 'region',
    paint: { 'line-color': '#0d9488', 'line-width': 2.2, 'line-dasharray': [2, 1.5] },
  });
}
