/**
 * SafeGrid map module — MapLibre rendering only.
 *
 * Responsibilities:
 * - create the map instance (lazy: `initMap` is called the first time the Map
 *   view is opened, so a hidden zero-size container is never measured);
 * - render regional /api/risk-zones polygons and the point-lookup cell;
 * - render hazard markers from /api/hazards;
 * - report map taps to the controller, which owns the /api/risk request.
 *
 * The controller never reads DOM content created here; it only passes data in.
 */

import maplibregl from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';

// Light basemap that matches the Civic Rescue surface palette.
const MAP_STYLE = 'https://basemaps.cartocdn.com/gl/positron-gl-style/style.json';

const RISK_SOURCE_ID = 'risk-zones';
const CELL_SOURCE_ID = 'selected-cell';

export const COLOR_HIGH = '#B91C1C';
export const COLOR_MODERATE = '#B45309';
export const COLOR_LOW = '#15803D';
export const COLOR_NO_DATA = '#475569';

const RISK_MATCH = [
  'match',
  ['get', 'risk_level'],
  'HIGH',
  COLOR_HIGH,
  'MODERATE',
  COLOR_MODERATE,
  'LOW',
  COLOR_LOW,
  COLOR_NO_DATA,
];

let markers = [];

/**
 * Creates the MapLibre map. Call once, when the Map view is first shown.
 *
 * handlers:
 *   onMapClick({ lat, lon })  — user tapped an empty part of the map
 *   onHazardSelect(hazard)    — user tapped a hazard marker
 *   onMapError()              — style/tile failure (e.g. offline)
 */
export function initMap(containerId = 'map', handlers = {}) {
  const map = new maplibregl.Map({
    container: containerId,
    style: MAP_STYLE,
    center: [74.85, 16.15], // Gokak pilot region [lng, lat]
    zoom: 9,
    attributionControl: true,
  });

  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');

  map.on('load', () => {
    setupSourcesAndLayers(map);
  });

  map.on('click', (event) => {
    if (typeof handlers.onMapClick !== 'function') {
      return;
    }
    handlers.onMapClick({
      lat: event.lngLat.lat,
      lon: event.lngLat.lng,
    });
  });

  map.on('error', () => {
    if (typeof handlers.onMapError === 'function') {
      handlers.onMapError();
    }
  });

  return map;
}

function setupSourcesAndLayers(map) {
  if (!map.getSource(RISK_SOURCE_ID)) {
    map.addSource(RISK_SOURCE_ID, {
      type: 'geojson',
      data: emptyCollection(),
    });
  }

  if (!map.getLayer('risk-zones-fill')) {
    map.addLayer({
      id: 'risk-zones-fill',
      type: 'fill',
      source: RISK_SOURCE_ID,
      paint: {
        'fill-color': RISK_MATCH,
        'fill-opacity': 0.18,
      },
    });
  }

  if (!map.getLayer('risk-zones-line')) {
    map.addLayer({
      id: 'risk-zones-line',
      type: 'line',
      source: RISK_SOURCE_ID,
      paint: {
        'line-color': RISK_MATCH,
        'line-width': 1.5,
        'line-opacity': 0.9,
      },
    });
  }

  if (!map.getSource(CELL_SOURCE_ID)) {
    map.addSource(CELL_SOURCE_ID, {
      type: 'geojson',
      data: emptyCollection(),
    });
  }

  if (!map.getLayer('selected-cell-fill')) {
    map.addLayer({
      id: 'selected-cell-fill',
      type: 'fill',
      source: CELL_SOURCE_ID,
      paint: {
        'fill-color': RISK_MATCH,
        'fill-opacity': 0.32,
      },
    });
  }

  if (!map.getLayer('selected-cell-line')) {
    map.addLayer({
      id: 'selected-cell-line',
      type: 'line',
      source: CELL_SOURCE_ID,
      paint: {
        'line-color': RISK_MATCH,
        'line-width': 3,
      },
    });
  }
}

function emptyCollection() {
  return { type: 'FeatureCollection', features: [] };
}

/**
 * Replaces the regional risk-zone polygons. Safe to call after `load`.
 */
export function updateRiskZones(map, geojson) {
  if (!map) {
    return;
  }
  const data =
    geojson && geojson.type === 'FeatureCollection'
      ? geojson
      : emptyCollection();

  const source = map.getSource(RISK_SOURCE_ID);
  if (source) {
    source.setData(data);
  }
}

/**
 * Draws the grid cell returned by /api/risk. An empty FeatureCollection is
 * written for outside-coverage / no-data responses so a previous cell can
 * never be mistaken for the new answer.
 */
export function showSelectedCell(map, payload) {
  if (!map) {
    return;
  }
  const source = map.getSource(CELL_SOURCE_ID);
  if (!source) {
    return;
  }

  const geometry = payload && payload.affected_area;
  const drawable =
    geometry &&
    typeof geometry === 'object' &&
    (geometry.type === 'Polygon' || geometry.type === 'MultiPolygon') &&
    Array.isArray(geometry.coordinates);

  if (!drawable) {
    source.setData(emptyCollection());
    return;
  }

  source.setData({
    type: 'FeatureCollection',
    features: [
      {
        type: 'Feature',
        geometry,
        properties: {
          risk_level: payload.risk_level || null,
          severity_score:
            typeof payload.severity_score === 'number'
              ? payload.severity_score
              : null,
          is_live: payload.is_live === true,
        },
      },
    ],
  });
}

export function clearSelectedCell(map) {
  if (!map) {
    return;
  }
  const source = map.getSource(CELL_SOURCE_ID);
  if (source) {
    source.setData(emptyCollection());
  }
}

/**
 * Renders neutral hazard point markers. Markers do not carry a risk rating.
 */
export function renderHazardMarkers(map, hazards, onSelect) {
  if (!map) {
    return;
  }

  markers.forEach((marker) => marker.remove());
  markers = [];

  const list = Array.isArray(hazards) ? hazards : [];

  list.forEach((hazard) => {
    if (
      typeof hazard?.latitude !== 'number' ||
      typeof hazard?.longitude !== 'number'
    ) {
      return;
    }

    const element = document.createElement('div');
    element.className = 'hazard-marker';
    element.setAttribute('role', 'img');
    element.setAttribute(
      'aria-label',
      `${hazard.hazard_type || 'Hazard'} marker`
    );

    const popup = new maplibregl.Popup({ offset: 16, closeButton: true }).setDOMContent(
      buildPopupContent(hazard)
    );

    const marker = new maplibregl.Marker({ element })
      .setLngLat([hazard.longitude, hazard.latitude])
      .setPopup(popup)
      .addTo(map);

    element.addEventListener('click', () => {
      if (typeof onSelect === 'function') {
        onSelect(hazard);
      }
    });

    markers.push(marker);
  });
}

function buildPopupContent(hazard) {
  const root = document.createElement('div');
  root.className = 'hazard-popup';

  const title = document.createElement('strong');
  title.textContent = String(hazard.hazard_type || 'Hazard').toUpperCase();
  root.appendChild(title);

  const rows = [
    ['Source', hazard.source || 'Unknown source'],
    [
      'Time',
      hazard.timestamp
        ? new Date(hazard.timestamp).toLocaleString()
        : hazard.created_at
          ? new Date(hazard.created_at).toLocaleString()
          : 'Unknown',
    ],
  ];

  if (hazard.magnitude != null) {
    rows.push(['Magnitude', hazard.magnitude]);
  }
  if (hazard.probability != null) {
    rows.push(['Probability', `${hazard.probability}%`]);
  }

  rows.forEach(([label, value]) => {
    const row = document.createElement('p');
    const strong = document.createElement('span');
    strong.className = 'hazard-popup-label';
    strong.textContent = `${label}: `;
    row.appendChild(strong);
    row.appendChild(document.createTextNode(String(value)));
    root.appendChild(row);
  });

  const note = document.createElement('small');
  note.textContent = 'Hazard event — no risk rating attached.';
  root.appendChild(note);

  return root;
}

/**
 * Shows whether the basemap is reachable. Data layers stay; tiles cannot.
 */
export function setMapOnlineState(map, online) {
  if (!map) {
    return;
  }
  const container = map.getContainer();
  if (container) {
    container.classList.toggle('is-offline', !online);
  }
}

/**
 * Moves the map to a point without yanking the view for nearby taps.
 */
export function flyToPoint(map, lon, lat) {
  if (!map) {
    return;
  }
  const current = map.getZoom();
  const target = current < 10 ? 10 : current;
  map.easeTo({
    center: [lon, lat],
    zoom: target,
    duration: 600,
  });
}
