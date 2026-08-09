/**
 * Region drawing: polygon, rectangle and circle, implemented directly against
 * MapLibre events. Hand-rolled rather than pulled from a draw plugin so the
 * demo has no plugin-compatibility surface, and so the circle is a true
 * geodesic rather than a screen-space ellipse.
 */
import type { GeoJSONSource, Map as MapLibreMap, MapMouseEvent } from 'maplibre-gl';

export type DrawMode = 'polygon' | 'rectangle' | 'circle' | null;

const EARTH_RADIUS_M = 6371008.8;
const CIRCLE_SEGMENTS = 64;

const HINTS: Record<Exclude<DrawMode, null>, string> = {
  polygon: 'Click to add points. Double-click or press Enter to close. Esc cancels.',
  rectangle: 'Drag to draw a rectangle. Esc cancels.',
  circle: 'Drag from the centre outwards. Esc cancels.',
};

export interface DrawController {
  setMode(mode: DrawMode): void;
  mode(): DrawMode;
  isActive(): boolean;
  clear(): void;
}

export function createDrawController(
  map: MapLibreMap,
  onRegion: (geometry: GeoJSON.Geometry | null, origin: string) => void,
  onHint: (hint: string) => void,
): DrawController {
  const empty: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] };
  map.addSource('draft', { type: 'geojson', data: empty });
  map.addLayer({
    id: 'draft-fill',
    type: 'fill',
    source: 'draft',
    paint: { 'fill-color': '#0f766e', 'fill-opacity': 0.14 },
  });
  map.addLayer({
    id: 'draft-line',
    type: 'line',
    source: 'draft',
    paint: { 'line-color': '#0f766e', 'line-width': 2.2, 'line-dasharray': [1.5, 1] },
  });
  map.addLayer({
    id: 'draft-vertex',
    type: 'circle',
    source: 'draft',
    filter: ['==', ['geometry-type'], 'Point'],
    paint: { 'circle-radius': 4, 'circle-color': '#0f766e' },
  });

  let mode: DrawMode = null;
  let vertices: [number, number][] = [];
  let dragStart: [number, number] | null = null;

  const setDraft = (features: GeoJSON.Feature[]) => {
    (map.getSource('draft') as GeoJSONSource).setData({
      type: 'FeatureCollection',
      features,
    });
  };

  const clearDraft = () => setDraft([]);

  const reset = () => {
    vertices = [];
    dragStart = null;
    clearDraft();
    map.dragPan.enable();
    map.doubleClickZoom.enable();
    map.getCanvas().style.cursor = '';
  };

  const finish = (geometry: GeoJSON.Geometry, origin: string) => {
    reset();
    mode = null;
    onHint('');
    onRegion(geometry, origin);
  };

  // -- polygon ------------------------------------------------------------
  const onPolygonClick = (event: MapMouseEvent) => {
    if (mode !== 'polygon') return;
    vertices.push([event.lngLat.lng, event.lngLat.lat]);
    drawPolygonDraft(vertices);
  };

  const onPolygonMove = (event: MapMouseEvent) => {
    if (mode !== 'polygon' || vertices.length === 0) return;
    drawPolygonDraft([...vertices, [event.lngLat.lng, event.lngLat.lat]]);
  };

  const drawPolygonDraft = (points: [number, number][]) => {
    const features: GeoJSON.Feature[] = points.map((coordinates) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates },
      properties: {},
    }));
    if (points.length >= 2) {
      features.push({
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: points },
        properties: {},
      });
    }
    setDraft(features);
  };

  const closePolygon = () => {
    if (vertices.length < 3) return;
    const ring = [...vertices, vertices[0]];
    finish({ type: 'Polygon', coordinates: [ring] }, 'polygon');
  };

  const onDoubleClick = (event: MapMouseEvent) => {
    if (mode !== 'polygon') return;
    event.preventDefault();
    closePolygon();
  };

  // -- rectangle and circle ----------------------------------------------
  const onDragStart = (event: MapMouseEvent) => {
    if (mode !== 'rectangle' && mode !== 'circle') return;
    event.preventDefault();
    dragStart = [event.lngLat.lng, event.lngLat.lat];
  };

  const onDragMove = (event: MapMouseEvent) => {
    if (!dragStart) return;
    const current: [number, number] = [event.lngLat.lng, event.lngLat.lat];
    const geometry = mode === 'rectangle'
      ? rectangle(dragStart, current)
      : circle(dragStart, haversine(dragStart, current));
    setDraft([{ type: 'Feature', geometry, properties: {} }]);
  };

  const onDragEnd = (event: MapMouseEvent) => {
    if (!dragStart) return;
    const current: [number, number] = [event.lngLat.lng, event.lngLat.lat];
    if (mode === 'rectangle') {
      // A click without a drag would produce a degenerate zero-area polygon.
      if (Math.abs(current[0] - dragStart[0]) < 1e-6) return reset();
      finish(rectangle(dragStart, current), 'rectangle');
    } else if (mode === 'circle') {
      const radius = haversine(dragStart, current);
      if (radius < 100) return reset();
      finish(circle(dragStart, radius), 'circle');
    }
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (!mode) return;
    if (event.key === 'Escape') {
      reset();
      mode = null;
      onHint('');
    } else if (event.key === 'Enter' && mode === 'polygon') {
      closePolygon();
    }
  };

  map.on('click', onPolygonClick);
  map.on('mousemove', onPolygonMove);
  map.on('dblclick', onDoubleClick);
  map.on('mousedown', onDragStart);
  map.on('mousemove', onDragMove);
  map.on('mouseup', onDragEnd);
  window.addEventListener('keydown', onKeyDown);

  return {
    setMode(next) {
      reset();
      mode = next;
      if (next) {
        onHint(HINTS[next]);
        map.getCanvas().style.cursor = 'crosshair';
        if (next !== 'polygon') map.dragPan.disable();
        map.doubleClickZoom.disable();
      } else {
        onHint('');
      }
    },
    mode: () => mode,
    isActive: () => mode !== null,
    clear() {
      reset();
      mode = null;
      onHint('');
      onRegion(null, 'cleared');
    },
  };
}

function rectangle(a: [number, number], b: [number, number]): GeoJSON.Polygon {
  const [west, east] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])];
  const [south, north] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
  return {
    type: 'Polygon',
    coordinates: [[
      [west, south],
      [east, south],
      [east, north],
      [west, north],
      [west, south],
    ]],
  };
}

/** A geodesic circle, so the region means the same thing the backend measures. */
function circle(centre: [number, number], radiusMetres: number): GeoJSON.Polygon {
  const [lon, lat] = centre;
  const latRad = (lat * Math.PI) / 180;
  const lonRad = (lon * Math.PI) / 180;
  const angular = radiusMetres / EARTH_RADIUS_M;
  const ring: [number, number][] = [];

  for (let i = 0; i <= CIRCLE_SEGMENTS; i += 1) {
    const bearing = (2 * Math.PI * i) / CIRCLE_SEGMENTS;
    const pointLat = Math.asin(
      Math.sin(latRad) * Math.cos(angular) + Math.cos(latRad) * Math.sin(angular) * Math.cos(bearing),
    );
    const pointLon =
      lonRad +
      Math.atan2(
        Math.sin(bearing) * Math.sin(angular) * Math.cos(latRad),
        Math.cos(angular) - Math.sin(latRad) * Math.sin(pointLat),
      );
    ring.push([(pointLon * 180) / Math.PI, (pointLat * 180) / Math.PI]);
  }
  return { type: 'Polygon', coordinates: [ring] };
}

function haversine(a: [number, number], b: [number, number]): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(b[1] - a[1]);
  const dLon = toRad(b[0] - a[0]);
  const lat1 = toRad(a[1]);
  const lat2 = toRad(b[1]);
  const h =
    Math.sin(dLat / 2) ** 2 + Math.sin(dLon / 2) ** 2 * Math.cos(lat1) * Math.cos(lat2);
  return 2 * EARTH_RADIUS_M * Math.asin(Math.sqrt(h));
}

export function boundsToPolygon(bounds: {
  west: number;
  south: number;
  east: number;
  north: number;
}): GeoJSON.Polygon {
  return rectangle([bounds.west, bounds.south], [bounds.east, bounds.north]);
}
