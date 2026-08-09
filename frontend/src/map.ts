import maplibregl, { Map as MapLibreMap, type StyleSpecification } from 'maplibre-gl';
import { fetchLayer } from './api';
import type { LayerName } from './types';

export const LAYER_ORDER: LayerName[] = [
  'admin', 'districts', 'groundwater', 'reaches', 'rivers', 'lakes', 'reservoirs',
  'utilities', 'settlements', 'stations', 'gauges', 'permit_locations',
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
  settlements: 'Towns & villages',
  permit_locations: 'Permit holder candidates (not intakes)',
};

// Tuned for the OpenStreetMap basemap, which is light. The previous palette was
// built for a flat dark background: pale cyan reaches and pale yellow gauges
// simply vanished once real terrain was underneath.
export const LAYER_COLORS: Record<LayerName, string> = {
  admin: '#37485f',
  districts: '#7c3aed',
  groundwater: '#9a7b4f',
  reaches: '#0369a1',
  rivers: '#1d4ed8',
  lakes: '#1e40af',
  reservoirs: '#0f766e',
  utilities: '#be123c',
  stations: '#c2410c',
  gauges: '#a16207',
  settlements: '#4b5563',
  permit_locations: '#dc2626',
};

// The flow network is dense and unnamed, so it starts hidden; the named OSM
// river layer is the better default view. The city and subsurface layers are
// hidden too: they are dense, cover only part of the country, and would bury
// the national picture if they came up switched on.
// Settlements stay VISIBLE. The agent searches the visible layers by default,
// so hiding them meant a question about a village found no village and fell
// back to the marz containing it — the layer existed and was unreachable.
// 1,068 points cost ~1k vertices and the radius scales down to 1px at national
// zoom, so they are cheap and unobtrusive.
export const DEFAULT_HIDDEN: LayerName[] = [
  'reaches', 'groundwater', 'utilities', 'districts', 'permit_locations',
];

const ARMENIA_BOUNDS: [number, number, number, number] = [43.4, 38.8, 46.7, 41.4];

// No `glyphs` key anywhere in the style: MapLibre validates it as a string when
// present, and an explicit `undefined` fails that check and aborts the whole
// style load. Nothing here renders text labels, so it is genuinely not needed —
// the flow arrows are an icon image for exactly this reason.
//
// OpenStreetMap raster is the base. It is an external dependency and the map
// will not draw terrain without a network, but a flat black country was worse:
// nothing on it could be located against a real place.
const BASEMAP_SOURCE = 'osm-raster';

const BASE_STYLE: StyleSpecification = {
  version: 8,
  sources: {
    [BASEMAP_SOURCE]: {
      type: 'raster',
      tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
      tileSize: 256,
      maxzoom: 19,
      attribution: '© OpenStreetMap contributors',
    },
  },
  layers: [
    // A pale backdrop shows through while tiles load, so the map never flashes
    // black before OSM arrives.
    { id: 'background', type: 'background', paint: { 'background-color': '#eef1f4' } },
    { id: BASEMAP_SOURCE, type: 'raster', source: BASEMAP_SOURCE },
  ],
};

/** A downstream chevron, drawn at runtime.
 *
 * The style carries no `glyphs` URL — adding one would mean depending on a font
 * server, and a bad value aborts the whole style load. Icons need no glyphs, so
 * the arrow is generated as image data instead of set as a text character.
 */
function flowArrowImage(size = 24): ImageData {
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d')!;
  // White on a dark outline. The arrow sits ON the reach line, which is dark
  // blue, so a dark arrow disappears into it — the chevron has to be the
  // lighter of the two.
  ctx.fillStyle = '#ffffff';
  ctx.strokeStyle = '#0b2f4a';
  ctx.lineWidth = size * 0.11;
  ctx.lineJoin = 'round';
  ctx.beginPath();
  // Points along +x, which is the direction the line is digitised in.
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
  setRegion(geometry: GeoJSON.Geometry | null): void;
  setHighlight(featureIds: string[]): void;
  setResultLayer(name: string, collection: GeoJSON.FeatureCollection | null): void;
  fitBounds(bbox: [number, number, number, number]): void;
  setBasemap(enabled: boolean): void;
  setStressHeatmap(byFeatureId: Record<string, number> | null): void;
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
        'Basemap © OpenStreetMap contributors · Boundaries © geoBoundaries (CC BY) · '
        + 'Hydrography & permit-holder candidates © OpenStreetMap (ODbL) · '
        + 'Flow network © HydroSHEDS/HydroRIVERS · '
        + 'Weather stations © NOAA GHCN · Rainfall © CHIRPS/WFP (CC BY) · '
        + 'Yerevan infrastructure © Yerevan Municipality · Groundwater © UNEP/GRID-Geneva · '
        + 'ERA5-Land/GloFAS via Open-Meteo (modelled) · Climate reference locations derived',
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
      // feature-state requires stable feature ids; the scenario heatmap writes
      // per-marz values onto the admin source through it.
      generateId: true,
    });
  });

  // Region, highlight and result overlays are always present but start empty.
  map.addSource('region', { type: 'geojson', data: empty });
  map.addSource('highlight', { type: 'geojson', data: empty });
  map.addSource('result', { type: 'geojson', data: empty });

  if (!map.hasImage('flow-arrow')) {
    map.addImage('flow-arrow', flowArrowImage(), { pixelRatio: 2 });
  }

  addDataLayers(map);
  addOverlayLayers(map);

  const interactive = [
    'admin-fill', 'districts-fill', 'groundwater-fill', 'groundwater-line',
    'reaches-line', 'rivers-line', 'lakes-fill', 'reservoirs-fill',
    'utilities-fill', 'utilities-line', 'utilities-circle',
    'settlements-circle', 'stations-circle', 'gauges-circle',
    'permit-locations-circle',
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

    setStressHeatmap(byFeatureId) {
      const on = byFeatureId !== null;
      for (const id of ['stress-fill', 'stress-outline']) {
        if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
      }
      // feature-state needs the source feature's own id, so the admin features
      // are matched by their index in the loaded collection.
      const collection = collections.get('admin');
      if (!collection) return;
      collection.features.forEach((feature, index) => {
        const key = (feature.properties as { id?: string } | null)?.id;
        const value = on && key ? byFeatureId[key] : undefined;
        map.setFeatureState(
          { source: 'admin', id: index },
          { stress: value === undefined ? -1 : value },
        );
      });
    },

    setBasemap(enabled) {
      // The basemap ships in the base style now, so this only hides it.
      if (map.getLayer(BASEMAP_SOURCE)) {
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
    case 'districts':
      return ['districts-fill', 'districts-line'];
    case 'settlements':
      return ['settlements-circle'];
    case 'permit_locations':
      return ['permit-locations-circle'];
  }
}

function addDataLayers(map: MapLibreMap): void {
  // Transparent, not filled. This layer used to paint every marz near-opaque
  // dark, which hid the basemap underneath — the country read as a black
  // silhouette. It stays clickable, which is why the fill exists at all.
  map.addLayer({
    id: 'admin-fill',
    type: 'fill',
    source: 'admin',
    filter: ['==', ['get', 'admin_level'], 'marz'],
    paint: { 'fill-color': '#ffffff', 'fill-opacity': 0.01 },
  });
  // Scenario choropleth. Drawn over admin but under every water layer, so the
  // rivers and lakes it is meant to explain stay legible on top of it.
  map.addLayer({
    id: 'stress-fill',
    type: 'fill',
    source: 'admin',
    layout: { visibility: 'none' },
    filter: ['==', ['get', 'admin_level'], 'marz'],
    paint: {
      // 'stress' is written onto the admin features at runtime by
      // setStressHeatmap; absent means transparent rather than dark.
      'fill-color': [
        'interpolate', ['linear'], ['coalesce', ['feature-state', 'stress'], -1],
        -1, 'rgba(0,0,0,0)',
        0, '#fee5d9',
        0.25, '#fcae91',
        0.5, '#fb6a4a',
        0.75, '#de2d26',
        1, '#a50f15',
      ],
      'fill-opacity': ['case', ['==', ['coalesce', ['feature-state', 'stress'], -1], -1], 0, 0.72],
    },
  });
  map.addLayer({
    id: 'stress-outline',
    type: 'line',
    source: 'admin',
    layout: { visibility: 'none' },
    filter: ['==', ['get', 'admin_level'], 'marz'],
    paint: { 'line-color': '#7f1d1d', 'line-width': 1.4, 'line-opacity': 0.9 },
  });

  map.addLayer({
    id: 'admin-line',
    type: 'line',
    source: 'admin',
    paint: { 'line-color': '#37485f', 'line-width': 1.1, 'line-opacity': 0.65 },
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
        0, 1.2,
        1, 2.0,
        10, 3.4,
        50, 5.2,
        100, 7,
      ],
      'line-opacity': 0.9,
    },
  });

  // Flow direction. HydroRIVERS digitises every reach downstream — verified
  // against NEXT_DOWN, 378 reaches agreeing and none disagreeing — so an icon
  // laid along the line points the way the water actually goes. Arrows only
  // appear once zoomed in enough to tell them apart.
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
      // Rotate with the map, not the screen, so arrows follow the channel.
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
      // Thicker at higher zoom so the network stays readable when zoomed out.
      'line-width': ['interpolate', ['linear'], ['zoom'], 6, 1.0, 10, 2.4, 14, 4.2],
      'line-opacity': 0.95,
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
    paint: { 'line-color': '#1e3a8a', 'line-width': 1.1 },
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
    paint: { 'line-color': '#0f766e', 'line-width': 1.3 },
  });

  // The national aquifer polygons are a geological map: 204 units tiling 98.8%
  // of Armenia wall to wall. Filling them painted the entire country one
  // colour, which said nothing — every point is over some aquifer. Only their
  // OUTLINES are drawn, so the layer shows where units divide.
  //
  // The localised features are the ones worth filling: Yerevan's shallow
  // groundwater bands, which cover a small part of one city.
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
      // Fault and mineral-water discharge zones are the actual groundwater
      // features, so they read strongly; aquifer unit boundaries stay faint.
      'line-color': [
        'match', ['get', 'subtype'],
        'zone', '#c2410c',
        'shallow_zone', '#2f8f6f',
        /* aquifer */ '#9a7b4f',
      ],
      'line-width': [
        'match', ['get', 'subtype'],
        'zone', 2.0,
        'shallow_zone', 1.0,
        0.6,
      ],
      'line-opacity': [
        'match', ['get', 'subtype'],
        'zone', 0.95,
        'shallow_zone', 0.9,
        0.45,
      ],
    },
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

  // 743 of the 1,862 utility features are pipes — mains, conduits, sewers and
  // storm drains. They were being buried under 177 area polygons drawn in one
  // flat pink at 0.35 opacity, which is what read as "pink rectangles". The
  // areas are now outlines with only a wash of fill, and the pipes are drawn
  // above them, coloured by what they carry.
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
        /* water_land */ '#0ea5e9',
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
        /* irrigation_source */ '#16a34a',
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

  // 1,068 places. Hamlets and villages only appear as you zoom in, so the
  // national view stays readable while a district view shows every village.
  map.addLayer({
    id: 'settlements-circle',
    type: 'circle',
    source: 'settlements',
    layout: { visibility: 'none' },
    paint: {
      'circle-radius': [
        'interpolate', ['linear'], ['zoom'],
        6, ['match', ['get', 'place'], 'city', 4, 'town', 2.6, 1.1],
        11, ['match', ['get', 'place'], 'city', 8, 'town', 6, 'village', 4, 3],
        14, ['match', ['get', 'place'], 'city', 12, 'town', 9, 'village', 6.5, 5],
      ],
      'circle-color': LAYER_COLORS.settlements,
      'circle-opacity': ['interpolate', ['linear'], ['zoom'], 6, 0.5, 10, 0.9],
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 1,
    },
  });

  map.addLayer({
    id: 'stations-circle',
    type: 'circle',
    source: 'stations',
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 3, 10, 5.5, 14, 8],
      'circle-color': LAYER_COLORS.stations,
      'circle-stroke-color': '#ffffff',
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
      'circle-opacity': ['case', ['get', 'active'], 1, 0.4],
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 1.2,
    },
  });

  // These points locate matched companies/facilities, not wells or intakes.
  // A hollow symbol keeps that uncertainty visible on the map itself.
  map.addLayer({
    id: 'permit-locations-circle',
    type: 'circle',
    source: 'permit_locations',
    layout: { visibility: 'none' },
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 4, 12, 7, 15, 10],
      'circle-color': 'rgba(255,123,114,0.2)',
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
