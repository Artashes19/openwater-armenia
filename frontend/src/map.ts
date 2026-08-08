import maplibregl, { Map as MapLibreMap, type StyleSpecification } from 'maplibre-gl';
import { fetchLayer } from './api';
import type { LayerName } from './types';

export const LAYER_ORDER: LayerName[] = [
  'admin', 'districts', 'groundwater', 'reaches', 'rivers', 'lakes', 'reservoirs',
  'utilities', 'stations', 'gauges',
];

export const LAYER_LABELS: Record<LayerName, string> = {
  admin: 'Administrative areas',
  districts: 'Yerevan districts',
  groundwater: 'Groundwater & aquifers',
  reaches: 'Flow network (by discharge)',
  rivers: 'Rivers',
  lakes: 'Lakes & ponds',
  reservoirs: 'Reservoirs',
  utilities: 'Water infrastructure (Yerevan)',
  // Not gauges: derived positions carrying ERA5 model estimates. The label has
  // to say so, because "observation point" implies an instrument.
  stations: 'Climate reference points',
  gauges: 'Weather stations (measured)',
};

export const LAYER_COLORS: Record<LayerName, string> = {
  admin: '#8fa3bf',
  districts: '#b08fd0',
  groundwater: '#9a7b4f',
  reaches: '#6fd4ff',
  rivers: '#4aa3df',
  lakes: '#2f7fd1',
  reservoirs: '#27c2b0',
  utilities: '#e2657f',
  stations: '#f0a63a',
  gauges: '#f5e05a',
};

// The flow network is dense and unnamed, so it starts hidden; the named OSM
// river layer is the better default view. The city and subsurface layers are
// hidden too: they are dense, cover only part of the country, and would bury
// the national picture if they came up switched on.
export const DEFAULT_HIDDEN: LayerName[] = [
  'reaches', 'groundwater', 'utilities', 'districts',
];

const ARMENIA_BOUNDS: [number, number, number, number] = [43.4, 38.8, 46.7, 41.4];

// A basemap is an external dependency, so the default style is fully
// self-contained: a flat background plus our own administrative polygons.
// The street basemap is opt-in from the sidebar.
// No `glyphs` key at all: MapLibre validates it as a string when present, and
// an explicit `undefined` fails that check and aborts the whole style load.
// Nothing here renders text labels, so the field is genuinely not needed.
const BASE_STYLE: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: 'background', type: 'background', paint: { 'background-color': '#0e1621' } }],
};

const BASEMAP_SOURCE = 'osm-raster';

export interface MapHandles {
  map: MapLibreMap;
  setLayerVisible(layer: LayerName, visible: boolean): void;
  isLayerVisible(layer: LayerName): boolean;
  visibleLayers(): LayerName[];
  setRegion(geometry: GeoJSON.Geometry | null): void;
  setHighlight(featureIds: string[]): void;
  setResultLayer(name: string, collection: GeoJSON.FeatureCollection | null): void;
  fitBounds(bbox: [number, number, number, number]): void;
  setBasemap(enabled: boolean): void;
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
    fitBoundsOptions: { padding: 40 },
    attributionControl: false,
  });

  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
  map.addControl(
    new maplibregl.AttributionControl({
      customAttribution:
        'Boundaries © geoBoundaries (CC BY) · Hydrography © OpenStreetMap contributors (ODbL) · '
        + 'Flow network © HydroSHEDS/HydroRIVERS · Precipitation ERA5-Land via Open-Meteo (CC BY) · '
        + 'Climate reference locations derived · Values modelled, not gauged',
    }),
    'bottom-right',
  );
  map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');

  await new Promise<void>((resolve) => map.on('load', () => resolve()));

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

  // Only the layers that start visible get their geometry now. Loading all ten
  // eagerly pushed ~174k vertices into GPU buffers on page load, which was
  // enough to lose the WebGL context — and once a page loses it, Chrome blocks
  // it from getting another. Hidden layers get an empty source of the right
  // name so the style below is valid; their data arrives on first toggle.
  const eager = LAYER_ORDER.filter((layer) => !DEFAULT_HIDDEN.includes(layer));
  const loaded = await Promise.all(eager.map((layer) => fetchLayer(layer)));
  eager.forEach((layer, index) => indexCollection(layer, loaded[index]));

  const pending = new Map<LayerName, Promise<void>>();
  const ensureLoaded = (layer: LayerName): Promise<void> => {
    if (collections.has(layer)) return Promise.resolve();
    let inflight = pending.get(layer);
    if (!inflight) {
      inflight = fetchLayer(layer)
        .then((collection) => {
          indexCollection(layer, collection);
          const source = map.getSource(layer) as maplibregl.GeoJSONSource | undefined;
          source?.setData(collection);
        })
        .catch((error) => {
          // A failed deferred load must not leave the layer permanently stuck.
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
    });
  });

  // Region, highlight and result overlays are always present but start empty.
  map.addSource('region', { type: 'geojson', data: empty });
  map.addSource('highlight', { type: 'geojson', data: empty });
  map.addSource('result', { type: 'geojson', data: empty });

  addDataLayers(map);
  addOverlayLayers(map);

  const interactive = [
    'admin-fill', 'districts-fill', 'groundwater-fill', 'reaches-line',
    'rivers-line', 'lakes-fill', 'reservoirs-fill', 'utilities-fill',
    'utilities-line', 'utilities-circle', 'stations-circle', 'gauges-circle',
  ];

  map.on('click', (event) => {
    const hits = map.queryRenderedFeatures(event.point, { layers: interactive });
    if (!hits.length) return;
    // Points and lines sit above polygons, so the first hit is the most specific.
    const id = (hits[0].properties as { id?: string } | null)?.id;
    if (id) onFeatureClick(id);
  });

  map.on('mousemove', (event) => {
    const hits = map.queryRenderedFeatures(event.point, { layers: interactive });
    map.getCanvas().style.cursor = hits.length ? 'pointer' : '';
  });

  const setData = (source: string, data: GeoJSON.FeatureCollection | GeoJSON.Feature) => {
    (map.getSource(source) as maplibregl.GeoJSONSource).setData(data);
  };

  return {
    map,

    setLayerVisible(layer, isVisible) {
      if (isVisible) visible.add(layer);
      else visible.delete(layer);
      // Fetch on first reveal. The toggle itself stays synchronous; the
      // geometry appears when it arrives.
      if (isVisible) void ensureLoaded(layer);
      for (const id of layerIdsFor(layer)) {
        if (map.getLayer(id)) {
          map.setLayoutProperty(id, 'visibility', isVisible ? 'visible' : 'none');
        }
      }
    },

    isLayerVisible: (layer) => visible.has(layer),
    visibleLayers: () => LAYER_ORDER.filter((layer) => visible.has(layer)),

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

      // The agent can name a feature from a layer the user never opened, so
      // its geometry is not in the index yet. Pull in whatever is still
      // deferred and redraw, rather than silently highlighting nothing.
      if (features.length < featureIds.length) {
        const missing = LAYER_ORDER.filter((layer) => !collections.has(layer));
        if (missing.length) {
          void Promise.all(missing.map((layer) => ensureLoaded(layer)))
            .then(() => setData('highlight', { type: 'FeatureCollection', features: collect() }))
            .catch(() => {
              /* highlighting is best-effort; the answer text still stands */
            });
        }
      }
    },

    setResultLayer(_name, collection) {
      setData('result', collection ?? empty);
    },

    fitBounds(bbox) {
      map.fitBounds(bbox, { padding: 80, maxZoom: 12, duration: 700 });
    },

    setBasemap(enabled) {
      if (enabled && !map.getSource(BASEMAP_SOURCE)) {
        map.addSource(BASEMAP_SOURCE, {
          type: 'raster',
          tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
          tileSize: 256,
          attribution: '© OpenStreetMap contributors',
        });
        map.addLayer(
          { id: BASEMAP_SOURCE, type: 'raster', source: BASEMAP_SOURCE, paint: { 'raster-opacity': 0.55 } },
          'admin-fill',
        );
      } else if (map.getLayer(BASEMAP_SOURCE)) {
        map.setLayoutProperty(BASEMAP_SOURCE, 'visibility', enabled ? 'visible' : 'none');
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
    case 'reaches':
      return ['reaches-line'];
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
      return ['utilities-fill', 'utilities-line', 'utilities-circle'];
    case 'districts':
      return ['districts-fill', 'districts-line'];
  }
}

function addDataLayers(map: MapLibreMap): void {
  map.addLayer({
    id: 'admin-fill',
    type: 'fill',
    source: 'admin',
    filter: ['==', ['get', 'admin_level'], 'marz'],
    paint: { 'fill-color': '#16212f', 'fill-opacity': 0.85 },
  });
  map.addLayer({
    id: 'admin-line',
    type: 'line',
    source: 'admin',
    paint: { 'line-color': LAYER_COLORS.admin, 'line-width': 0.8, 'line-opacity': 0.7 },
  });

  // Width encodes real modelled discharge, so the trunk network reads at a
  // glance. Log-ish stops because discharge spans four orders of magnitude.
  map.addLayer({
    id: 'reaches-line',
    type: 'line',
    source: 'reaches',
    layout: { visibility: 'none' },
    paint: {
      'line-color': LAYER_COLORS.reaches,
      'line-width': [
        'interpolate', ['linear'], ['get', 'discharge_avg_m3s'],
        0, 0.4,
        1, 1.2,
        10, 2.6,
        50, 4.5,
        100, 6,
      ],
      'line-opacity': 0.75,
    },
  });

  map.addLayer({
    id: 'rivers-line',
    type: 'line',
    source: 'rivers',
    paint: {
      'line-color': LAYER_COLORS.rivers,
      // Thicker at higher zoom so the network stays readable when zoomed out.
      'line-width': ['interpolate', ['linear'], ['zoom'], 6, 0.6, 10, 1.8, 14, 3.5],
      'line-opacity': 0.9,
    },
  });

  map.addLayer({
    id: 'lakes-fill',
    type: 'fill',
    source: 'lakes',
    paint: { 'fill-color': LAYER_COLORS.lakes, 'fill-opacity': 0.75 },
  });
  map.addLayer({
    id: 'lakes-line',
    type: 'line',
    source: 'lakes',
    paint: { 'line-color': '#7fc4ff', 'line-width': 0.6 },
  });

  map.addLayer({
    id: 'reservoirs-fill',
    type: 'fill',
    source: 'reservoirs',
    paint: { 'fill-color': LAYER_COLORS.reservoirs, 'fill-opacity': 0.8 },
  });
  map.addLayer({
    id: 'reservoirs-line',
    type: 'line',
    source: 'reservoirs',
    paint: { 'line-color': '#7ff0e2', 'line-width': 0.8 },
  });

  // Subsurface goes underneath the surface water it sits below. Aquifers are
  // polygons; the zone features are fault and boundary lines, hence both.
  map.addLayer({
    id: 'groundwater-fill',
    type: 'fill',
    source: 'groundwater',
    layout: { visibility: 'none' },
    filter: ['!=', ['get', 'subtype'], 'zone'],
    paint: { 'fill-color': LAYER_COLORS.groundwater, 'fill-opacity': 0.28 },
  });
  map.addLayer({
    id: 'groundwater-line',
    type: 'line',
    source: 'groundwater',
    layout: { visibility: 'none' },
    paint: { 'line-color': LAYER_COLORS.groundwater, 'line-width': 0.7, 'line-opacity': 0.85 },
  });

  map.addLayer({
    id: 'districts-fill',
    type: 'fill',
    source: 'districts',
    layout: { visibility: 'none' },
    paint: { 'fill-color': LAYER_COLORS.districts, 'fill-opacity': 0.12 },
  });
  map.addLayer({
    id: 'districts-line',
    type: 'line',
    source: 'districts',
    layout: { visibility: 'none' },
    paint: { 'line-color': LAYER_COLORS.districts, 'line-width': 1.1, 'line-opacity': 0.9 },
  });

  // Utilities mix polygons (reservoirs, unsewered areas), lines (mains,
  // sewers) and points (fountains), so all three paint types are needed.
  map.addLayer({
    id: 'utilities-fill',
    type: 'fill',
    source: 'utilities',
    layout: { visibility: 'none' },
    paint: { 'fill-color': LAYER_COLORS.utilities, 'fill-opacity': 0.35 },
  });
  map.addLayer({
    id: 'utilities-line',
    type: 'line',
    source: 'utilities',
    layout: { visibility: 'none' },
    paint: {
      'line-color': LAYER_COLORS.utilities,
      'line-width': ['interpolate', ['linear'], ['zoom'], 10, 0.8, 14, 2.4],
      'line-opacity': 0.9,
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
      'circle-stroke-color': '#2b0d13',
      'circle-stroke-width': 0.6,
    },
  });

  map.addLayer({
    id: 'stations-circle',
    type: 'circle',
    source: 'stations',
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 3, 10, 5.5, 14, 8],
      'circle-color': LAYER_COLORS.stations,
      'circle-stroke-color': '#1a1005',
      'circle-stroke-width': 1,
    },
  });

  // Real measuring stations sit above the derived points and are drawn as a
  // square-ish larger marker: the visual difference is the point. Stations
  // that stopped reporting are dimmed rather than hidden.
  map.addLayer({
    id: 'gauges-circle',
    type: 'circle',
    source: 'gauges',
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 3.5, 10, 6.5, 14, 9],
      'circle-color': LAYER_COLORS.gauges,
      'circle-opacity': ['case', ['get', 'active'], 0.95, 0.35],
      'circle-stroke-color': '#2b2405',
      'circle-stroke-width': 1.2,
    },
  });
}

function addOverlayLayers(map: MapLibreMap): void {
  map.addLayer({
    id: 'result-fill',
    type: 'fill',
    source: 'result',
    filter: ['==', ['geometry-type'], 'Polygon'],
    paint: { 'fill-color': '#c678f5', 'fill-opacity': 0.35 },
  });
  map.addLayer({
    id: 'result-line',
    type: 'line',
    source: 'result',
    paint: { 'line-color': '#c678f5', 'line-width': 2.5 },
  });
  map.addLayer({
    id: 'result-circle',
    type: 'circle',
    source: 'result',
    filter: ['==', ['geometry-type'], 'Point'],
    paint: { 'circle-radius': 7, 'circle-color': '#c678f5', 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 },
  });

  map.addLayer({
    id: 'highlight-line',
    type: 'line',
    source: 'highlight',
    paint: { 'line-color': '#ffd166', 'line-width': 4, 'line-opacity': 0.95 },
  });
  map.addLayer({
    id: 'highlight-circle',
    type: 'circle',
    source: 'highlight',
    filter: ['==', ['geometry-type'], 'Point'],
    paint: {
      'circle-radius': 11,
      'circle-color': 'rgba(255,209,102,0.25)',
      'circle-stroke-color': '#ffd166',
      'circle-stroke-width': 3,
    },
  });

  map.addLayer({
    id: 'region-fill',
    type: 'fill',
    source: 'region',
    paint: { 'fill-color': '#5ce1e6', 'fill-opacity': 0.1 },
  });
  map.addLayer({
    id: 'region-line',
    type: 'line',
    source: 'region',
    paint: { 'line-color': '#5ce1e6', 'line-width': 2, 'line-dasharray': [2, 1.5] },
  });
}
