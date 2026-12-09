/**
 * SafeGrid — application controller.
 *
 * One state object drives the Home card, the Map panel and the SOS view so the
 * three surfaces can never disagree. Risk levels come only from
 * GET /api/risk?lat=&lon=; nothing here invents a level.
 *
 * State precedence (see applyPayload):
 *   scored cell  -> HIGH / MODERATE / LOW
 *   outside      -> OUTSIDE COVERAGE  (never LOW)
 *   inside, none -> NO CELL DATA      (never LOW)
 *   fetch failed -> OFFLINE / NO CACHED DATA
 */

import {
  initMap,
  updateRiskZones,
  showSelectedCell,
  clearSelectedCell,
  renderHazardMarkers,
  setMapOnlineState,
  flyToPoint,
} from './map/index.js';
import { fetchHazards, fetchRiskZones, fetchRiskAtPoint } from './api/client.js';
import { getStoredGridCellRisk } from './offline/storage.js';
import { hasRiskLevel, markPointRiskCached } from './offline/policy.js';

const SW_REGISTRATION_ENABLED = true;

const RISK_COPY = {
  high: {
    tone: 'high',
    pill: 'RED ZONE',
    icon: 'warning',
    headline: 'HIGH RISK',
    summary:
      'Severe flood risk in this grid square. Move to higher ground or an upper floor and follow official evacuation orders.',
  },
  moderate: {
    tone: 'moderate',
    pill: 'YELLOW ZONE',
    icon: 'info',
    headline: 'MODERATE RISK',
    summary:
      'Elevated flood risk. Avoid underpasses and low-lying roads, and keep your emergency kit within reach.',
  },
  low: {
    tone: 'low',
    pill: 'GREEN ZONE',
    icon: 'check',
    headline: 'LOW RISK',
    summary:
      'Low risk does not mean safe. Keep monitoring official weather advisories and be ready to move.',
  },
  outside: {
    tone: 'unknown',
    pill: 'OUTSIDE COVERAGE',
    icon: 'pin',
    headline: 'NOT SCORED',
    summary:
      'Outside pilot coverage area. SafeGrid does not model this location.',
  },
  no_data: {
    tone: 'unknown',
    pill: 'NO CELL DATA',
    icon: 'info',
    headline: 'NOT SCORED',
    summary:
      'Inside the coverage area, but no grid score is available yet for this cell.',
  },
  offline: {
    tone: 'unknown',
    pill: 'OFFLINE',
    icon: 'wifi-off',
    headline: 'NO CACHED DATA',
    summary:
      'No cached data available for this location. Connect to load the latest grid score.',
  },
  unknown: {
    tone: 'unknown',
    pill: 'ZONE UNKNOWN',
    icon: 'locate',
    headline: 'RISK UNKNOWN',
    summary: 'Tap Detect location to assess flood risk for your area.',
  },
};

const VIEWS = ['home', 'map', 'sos', 'guidelines'];

const state = {
  view: 'home',
  zone: 'UNKNOWN',
  cellId: null,
  severity: null,
  precipitation: null,
  generatedAt: null,
  cachedAt: null,
  isLive: false,
  hasScore: false,
  inCoverage: null,
  reason: null,
  coords: null,
  accuracy: null,
  assessmentTime: null,
  online: typeof navigator !== 'undefined' ? navigator.onLine : true,
  busy: false,
  locating: false,
  error: null,
  lastPayload: null,
  payloadRiskLevel: null,
  payloadAffectedArea: null,
};

let mapInstance = null;
let mapLoaded = false;
let regionalLoaded = false;
let requestSeq = 0;
let feedbackTimer = null;

const $ = (id) => document.getElementById(id);

/* -------------------------------------------------------------------------- */
/* Helpers                                                                    */
/* -------------------------------------------------------------------------- */

function numOrNull(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function formatNumber(value, digits = 1) {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return '—';
  }
  return value.toFixed(digits).replace(/\.0+$/, '');
}

function formatTime(iso) {
  if (!iso) {
    return null;
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function shortCellId(cellId) {
  if (!cellId) {
    return null;
  }
  const parts = String(cellId).split(':');
  if (parts.length >= 4) {
    return `${parts[2]}:${parts[3]}`;
  }
  return String(cellId);
}

function formatCoordinate(lat, lon) {
  const latDir = lat >= 0 ? 'N' : 'S';
  const lonDir = lon >= 0 ? 'E' : 'W';
  return `${Math.abs(lat).toFixed(5)}° ${latDir}, ${Math.abs(lon).toFixed(5)}° ${lonDir}`;
}

function setStatusClass(element, className) {
  if (!element) {
    return;
  }
  element.classList.remove(
    'status-unknown',
    'status-live',
    'status-cached',
    'status-offline'
  );
  element.classList.add(className);
}

function setIcon(svg, iconName) {
  if (!svg) {
    return;
  }
  const use = svg.querySelector('use');
  if (use) {
    use.setAttribute('href', `#i-${iconName}`);
  }
}

function setText(element, text) {
  if (element) {
    element.textContent = text;
  }
}

function setHidden(element, hidden) {
  if (element) {
    element.hidden = hidden;
  }
}

function resolveStateKey() {
  if (state.zone === 'HIGH' || state.zone === 'MODERATE' || state.zone === 'LOW') {
    return state.zone.toLowerCase();
  }
  if (state.inCoverage === false) {
    return 'outside';
  }
  if (state.reason === 'no_data') {
    return 'no_data';
  }
  if (state.reason === 'offline' || state.reason === 'no_cache') {
    return 'offline';
  }
  return 'unknown';
}

function zoneLabel() {
  if (state.zone === 'HIGH' || state.zone === 'MODERATE' || state.zone === 'LOW') {
    return `${state.zone} RISK ZONE`;
  }
  return 'NOT SCORED';
}

/* -------------------------------------------------------------------------- */
/* Rendering                                                                  */
/* -------------------------------------------------------------------------- */

function render() {
  const key = resolveStateKey();
  const copy = RISK_COPY[key] || RISK_COPY.unknown;
  const card = $('risk-status-card');

  if (card) {
    card.classList.remove('risk-high', 'risk-moderate', 'risk-low', 'risk-unknown');
    card.classList.add(`risk-${copy.tone}`);
  }

  setText($('risk-pill-text'), copy.pill);
  setIcon($('risk-pill-icon'), copy.icon);
  setText($('risk-headline'), copy.headline);
  setText(
    $('risk-summary'),
    key === 'unknown' && state.error ? state.error : copy.summary
  );

  const cell = shortCellId(state.cellId);
  const gridEl = $('risk-grid-id');
  setText(gridEl, cell ? `GRID ${cell}` : 'GRID —');
  if (gridEl) {
    gridEl.title = state.cellId || 'No scored grid square';
  }

  renderFreshness();
  renderZoneScale(key);
  renderMetrics();
  renderProvenance(key, copy);
  renderHeader(key);
  renderSos();
  renderMapPanel(key, copy);
}

function renderFreshness() {
  const badge = $('risk-freshness');
  if (!badge) {
    return;
  }

  if (!state.hasScore) {
    badge.hidden = true;
    badge.textContent = '—';
    badge.classList.remove('is-live', 'is-cached');
    return;
  }

  const live = state.isLive && state.online;
  badge.hidden = false;
  badge.textContent = live ? 'LIVE' : 'CACHED';
  badge.classList.toggle('is-live', live);
  badge.classList.toggle('is-cached', !live);
}

function renderZoneScale(key) {
  const steps = document.querySelectorAll('#zone-scale .zone-step');
  steps.forEach((step) => {
    step.classList.toggle('is-active', step.dataset.zone === key);
  });
}

function renderMetrics() {
  setText(
    $('metric-rain'),
    state.precipitation === null ? '—' : `${formatNumber(state.precipitation)} mm`
  );
  setText(
    $('metric-severity'),
    state.severity === null ? '—' : state.severity.toFixed(1)
  );
}

function renderProvenance(key, copy) {
  const banner = $('cached-banner');
  const text = $('cached-text');
  if (!banner || !text) {
    return;
  }

  banner.classList.remove(
    'provenance-unknown',
    'provenance-live',
    'provenance-cached',
    'provenance-offline'
  );

  const time = formatTime(state.generatedAt || state.cachedAt);

  if (!state.online) {
    banner.classList.add('provenance-offline');
    if (state.hasScore) {
      text.textContent = `Offline. Showing the last grid score loaded on this device${
        time ? ` from ${time}` : ''
      }.`;
    } else {
      text.textContent =
        'Offline and no cached score for this location. SafeGrid will not guess a risk level.';
    }
    return;
  }

  if (key === 'high' || key === 'moderate' || key === 'low') {
    if (state.isLive) {
      banner.classList.add('provenance-live');
      text.textContent = `Live grid data${time ? ` · updated ${time}` : ''}.`;
    } else {
      banner.classList.add('provenance-cached');
      text.textContent = `Cached grid score${time ? ` from ${time}` : ''}. Treat it as a snapshot, not a live warning.`;
    }
    return;
  }

  if (key === 'outside' || key === 'no_data') {
    banner.classList.add('provenance-cached');
    text.textContent = copy.summary;
    return;
  }

  if (key === 'offline') {
    banner.classList.add('provenance-offline');
    text.textContent = copy.summary;
    return;
  }

  banner.classList.add('provenance-unknown');
  text.textContent = state.locating
    ? 'Locating your device…'
    : state.error || 'Tap Detect location to begin. SafeGrid needs a location to score risk.';
}

function renderHeader(key) {
  const pill = $('conn-status');
  const label = $('conn-label');
  const icon = $('conn-icon');

  let status = 'unknown';
  let text = 'NO DATA';
  let iconName = 'wifi-off';

  if (!state.online) {
    status = 'offline';
    text = 'OFFLINE';
    iconName = 'wifi-off';
  } else if (state.hasScore) {
    if (state.isLive) {
      status = 'live';
      text = 'LIVE';
      iconName = 'wifi';
    } else {
      status = 'cached';
      text = 'CACHED';
      iconName = 'wifi-off';
    }
  } else if (key === 'offline') {
    status = 'offline';
    text = 'OFFLINE';
  } else if (key === 'outside' || key === 'no_data') {
    text = 'NOT SCORED';
  } else if (!state.coords) {
    text = 'AWAITING GPS';
  }

  setStatusClass(pill, `status-${status}`);
  setText(label, text);
  setIcon(icon, iconName);

  const subtitle = $('app-subtitle');
  if (state.cellId) {
    setText(subtitle, `Grid ${shortCellId(state.cellId)}`);
  } else if (state.coords) {
    setText(
      subtitle,
      `${state.coords.lat.toFixed(2)}° N, ${state.coords.lon.toFixed(2)}° E`
    );
  } else {
    setText(subtitle, 'Pilot region · Gokak');
  }
}

function renderSos() {
  const hasCoords = Boolean(state.coords);
  const coordsEl = $('gps-coords');
  const accuracyEl = $('gps-accuracy');
  const gridEl = $('gps-grid');
  const copyBtn = $('copy-gps-btn');
  const smsLink = $('share-sms-link');

  if (coordsEl) {
    coordsEl.textContent = hasCoords
      ? formatCoordinate(state.coords.lat, state.coords.lon)
      : 'GPS coordinates pending';
  }

  if (accuracyEl) {
    if (hasCoords && state.accuracy !== null) {
      accuracyEl.textContent = `±${state.accuracy} m`;
      accuracyEl.classList.add('is-locked');
    } else {
      accuracyEl.textContent = 'GPS pending';
      accuracyEl.classList.remove('is-locked');
    }
  }

  const cell = shortCellId(state.cellId);
  setText(
    gridEl,
    hasCoords
      ? `Grid square ${cell || '—'} · ${zoneLabel()}`
      : 'Grid square — · zone unknown'
  );

  if (copyBtn) {
    copyBtn.disabled = !hasCoords;
  }

  if (smsLink) {
    const href = buildSmsHref();
    if (href) {
      smsLink.setAttribute('href', href);
      smsLink.setAttribute('aria-disabled', 'false');
      smsLink.classList.remove('is-disabled');
    } else {
      smsLink.setAttribute('href', 'sms:');
      smsLink.setAttribute('aria-disabled', 'true');
      smsLink.classList.add('is-disabled');
    }
  }
}

function renderMapPanel(key, copy) {
  const pill = $('map-panel-pill');
  const body = $('map-panel-body');

  if (!pill || !body) {
    return;
  }

  let pillText = 'NO SELECTION';
  let pillClass = 'mini-pill-unknown';

  if (state.hasScore) {
    pillText = `${state.zone} RISK`;
    pillClass = `mini-pill-${state.zone.toLowerCase()}`;
  } else if (state.coords) {
    pillText = 'NOT SCORED';
    pillClass = 'mini-pill-unknown';
  }

  pill.className = `mini-pill ${pillClass}`;
  pill.textContent = pillText;

  body.textContent = state.coords
    ? copy.summary
    : 'Tap the map or use Detect location to check flood risk for a point.';

  setText(
    $('map-panel-rain'),
    state.precipitation === null ? '—' : `${formatNumber(state.precipitation)} mm`
  );
  setText(
    $('map-panel-severity'),
    state.severity === null ? '—' : state.severity.toFixed(1)
  );
}

/* -------------------------------------------------------------------------- */
/* Risk requests                                                              */
/* -------------------------------------------------------------------------- */

function applyPayload(payload, lat, lon) {
  // Restoring a cached cell may have no known request point (records
  // saved before coords were stored): keep coords unset rather than
  // inventing NaN coordinates for the GPS readouts.
  state.coords =
    lat != null && lon != null && Number.isFinite(lat) && Number.isFinite(lon)
      ? { lat, lon }
      : state.coords;
  state.payloadRiskLevel =
    typeof payload.risk_level === 'string' ? payload.risk_level.toUpperCase() : null;
  state.zone = state.payloadRiskLevel || 'UNKNOWN';
  state.cellId = payload.cell_id || null;
  state.inCoverage =
    payload.in_coverage === true ? true : payload.in_coverage === false ? false : null;
  state.reason = payload.reason || null;
  state.hasScore = Boolean(
    state.payloadRiskLevel && payload.in_coverage !== false
  );
  state.severity = numOrNull(payload.severity_score);
  state.precipitation = numOrNull(payload.precipitation_mm);
  state.generatedAt = payload.generated_at || null;
  state.cachedAt = payload.cached_at || null;
  state.isLive = payload.is_live === true;
  state.assessmentTime =
    state.generatedAt || payload.computed_at || new Date().toISOString();
  state.lastPayload = payload;
  state.payloadAffectedArea = payload.affected_area || null;
  state.error = null;
  state.locating = false;

  if (mapInstance) {
    if (state.hasScore && state.payloadAffectedArea) {
      showSelectedCell(mapInstance, payload);
    } else {
      clearSelectedCell(mapInstance);
    }
  }
}

function applyFailure() {
  state.zone = 'UNKNOWN';
  state.hasScore = false;
  state.cellId = null;
  state.inCoverage = null;
  state.reason = 'offline';
  state.severity = null;
  state.precipitation = null;
  state.generatedAt = null;
  state.cachedAt = null;
  state.isLive = false;
  state.assessmentTime = null;
  state.lastPayload = null;
  state.payloadRiskLevel = null;
  state.payloadAffectedArea = null;
  state.locating = false;

  if (mapInstance) {
    clearSelectedCell(mapInstance);
  }
}

async function requestPointRisk(lat, lon, { fly = false } = {}) {
  const seq = ++requestSeq;
  state.busy = true;
  setBusy(true);

  try {
    const payload = await fetchRiskAtPoint(lat, lon);
    if (seq !== requestSeq) {
      return;
    }
    applyPayload(payload, lat, lon);
    if (fly && mapInstance) {
      flyToPoint(mapInstance, lon, lat);
    }
  } catch (error) {
    if (seq !== requestSeq) {
      return;
    }
    console.warn('Point risk lookup failed:', error);
    applyFailure();
  } finally {
    if (seq === requestSeq) {
      state.busy = false;
      setBusy(false);
      render();
    }
  }
}

function setBusy(busy) {
  const homeBtn = $('btn-detect-location-home');
  const mapBtn = $('btn-detect-location');
  const sosBtn = $('btn-detect-location-sos');
  [homeBtn, mapBtn, sosBtn].forEach((button) => {
    if (button) {
      button.disabled = busy;
    }
  });
}

/* -------------------------------------------------------------------------- */
/* Geolocation                                                                */
/* -------------------------------------------------------------------------- */

function handleGeolocationError(error) {
  state.locating = false;
  state.busy = false;
  setBusy(false);

  if (error && error.code === 1) {
    state.error =
      'Location permission denied. Enable it, or tap the map to check a point.';
  } else if (error && error.code === 3) {
    state.error = 'Location request timed out. Try again near a window or outdoors.';
  } else {
    state.error = 'Could not read your location. You can still check a point on the map.';
  }

  render();
}

function detectLocation() {
  if (state.busy || !('geolocation' in navigator)) {
    if (!('geolocation' in navigator)) {
      state.error = 'Geolocation is not available in this browser. Check a point on the map instead.';
      render();
    }
    return;
  }

  state.locating = true;
  state.busy = true;
  state.error = null;
  setBusy(true);
  render();

  navigator.geolocation.getCurrentPosition(
    (position) => {
      const lat = position.coords.latitude;
      const lon = position.coords.longitude;
      state.coords = { lat, lon };
      state.accuracy = Math.round(position.coords.accuracy || 0);
      state.locating = false;
      void requestPointRisk(lat, lon, { fly: state.view === 'map' });
    },
    handleGeolocationError,
    { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 }
  );
}

/* -------------------------------------------------------------------------- */
/* SOS actions                                                                */
/* -------------------------------------------------------------------------- */

function buildGpsText() {
  if (!state.coords) {
    return null;
  }
  const accuracy = state.accuracy !== null ? ` (±${state.accuracy} m)` : '';
  const cell = shortCellId(state.cellId);
  const grid = cell ? ` Grid ${cell}.` : '';
  return `${formatCoordinate(state.coords.lat, state.coords.lon)}${accuracy}.${grid} Zone: ${zoneLabel()}.`;
}

function buildSmsHref() {
  if (!state.coords) {
    return null;
  }
  const cell = shortCellId(state.cellId);
  const parts = [
    'SOS SafeGrid alert: I need help.',
    `Location: ${formatCoordinate(state.coords.lat, state.coords.lon)}${
      state.accuracy !== null ? ` (±${state.accuracy} m)` : ''
    }.`,
    cell ? `Grid square: ${cell}.` : null,
    `SafeGrid zone: ${zoneLabel()}.`,
    'Academic prototype alert — not a dispatch service.',
  ].filter(Boolean);

  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent);
  return `sms:${isIOS ? '&' : '?'}body=${encodeURIComponent(parts.join(' '))}`;
}

async function copyGps() {
  const text = buildGpsText();
  if (!text) {
    return;
  }

  let copied = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      copied = true;
    }
  } catch (error) {
    copied = false;
  }

  if (!copied) {
    copied = fallbackCopy(text);
  }

  const feedback = $('copy-feedback');
  if (feedback) {
    feedback.textContent = copied
      ? 'Coordinates copied to clipboard.'
      : 'Could not copy automatically. Select the coordinates and copy them manually.';
    feedback.hidden = false;
    if (feedbackTimer) {
      clearTimeout(feedbackTimer);
    }
    feedbackTimer = setTimeout(() => {
      feedback.hidden = true;
    }, 3200);
  }
}

function fallbackCopy(text) {
  try {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(area);
    return ok;
  } catch (error) {
    return false;
  }
}

/* -------------------------------------------------------------------------- */
/* Map                                                                        */
/* -------------------------------------------------------------------------- */

function ensureMap() {
  if (mapInstance) {
    scheduleMapResize();
    return;
  }

  mapInstance = initMap('map', {
    onMapClick: ({ lat, lon }) => {
      if (state.busy) {
        return;
      }
      state.coords = { lat, lon };
      void requestPointRisk(lat, lon, { fly: true });
    },
    onMapError: () => {
      if (!navigator.onLine) {
        setMapOnlineState(mapInstance, false);
        setHidden($('map-offline-notice'), false);
      }
    },
  });

  mapInstance.on('load', onMapLoad);
}

function scheduleMapResize() {
  if (!mapInstance) {
    return;
  }
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      if (mapInstance) {
        mapInstance.resize();
      }
    });
  });
}

function onMapLoad() {
  mapLoaded = true;
  setMapOnlineState(mapInstance, navigator.onLine);
  setHidden($('map-offline-notice'), navigator.onLine);

  if (state.lastPayload && state.hasScore && state.payloadAffectedArea) {
    showSelectedCell(mapInstance, state.lastPayload);
  }

  void loadRegionalLayers();
}

async function loadRegionalLayers() {
  if (regionalLoaded || !mapInstance) {
    return;
  }
  regionalLoaded = true;

  try {
    const [hazardPayload, zones] = await Promise.all([
      fetchHazards().catch((error) => {
        console.warn('Hazards unavailable:', error);
        return null;
      }),
      fetchRiskZones().catch((error) => {
        console.warn('Regional risk zones unavailable:', error);
        return null;
      }),
    ]);

    if (hazardPayload && Array.isArray(hazardPayload.hazards)) {
      renderHazardMarkers(mapInstance, hazardPayload.hazards, (hazard) => {
        if (
          typeof hazard.latitude === 'number' &&
          typeof hazard.longitude === 'number'
        ) {
          flyToPoint(mapInstance, hazard.longitude, hazard.latitude);
        }
      });
    }

    if (zones && Array.isArray(zones.features)) {
      updateRiskZones(mapInstance, zones);
    }
  } catch (error) {
    console.warn('Regional map data failed to load:', error);
  }
}

/* -------------------------------------------------------------------------- */
/* Views                                                                      */
/* -------------------------------------------------------------------------- */

function switchView(name) {
  if (!VIEWS.includes(name)) {
    return;
  }

  state.view = name;
  const app = $('app');
  if (app) {
    app.dataset.view = name;
  }
  document.body.dataset.view = name;

  VIEWS.forEach((view) => {
    const section = $(`view-${view}`);
    if (section) {
      section.hidden = view !== name;
    }
  });

  document.querySelectorAll('.nav-btn').forEach((button) => {
    const active = button.dataset.view === name;
    button.classList.toggle('is-active', active);
    if (active) {
      button.setAttribute('aria-current', 'page');
    } else {
      button.removeAttribute('aria-current');
    }
  });

  if (name === 'map') {
    ensureMap();
    scheduleMapResize();
  }

  window.scrollTo({ top: 0, behavior: 'auto' });
}

/* -------------------------------------------------------------------------- */
/* Guidelines                                                                 */
/* -------------------------------------------------------------------------- */

function initGuidelines() {
  const tabs = Array.from(document.querySelectorAll('.guide-tab'));
  const panels = Array.from(document.querySelectorAll('.guide-panel'));
  if (!tabs.length) {
    return;
  }

  const activate = (index, focus = false) => {
    const tab = tabs[index];
    if (!tab) {
      return;
    }
    const panelId = tab.getAttribute('aria-controls');

    tabs.forEach((item, itemIndex) => {
      const active = itemIndex === index;
      item.classList.toggle('is-active', active);
      item.setAttribute('aria-selected', active ? 'true' : 'false');
      item.tabIndex = active ? 0 : -1;
    });

    panels.forEach((panel) => {
      panel.hidden = panel.id !== panelId;
    });

    if (focus) {
      tab.focus();
    }
  };

  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => activate(index));
    tab.addEventListener('keydown', (event) => {
      let next = index;
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
        next = (index + 1) % tabs.length;
      } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
        next = (index - 1 + tabs.length) % tabs.length;
      } else if (event.key === 'Home') {
        next = 0;
      } else if (event.key === 'End') {
        next = tabs.length - 1;
      } else {
        return;
      }
      event.preventDefault();
      activate(next, true);
    });
  });
}

/* -------------------------------------------------------------------------- */
/* Boot                                                                       */
/* -------------------------------------------------------------------------- */

/**
 * Restore the last SCORED cell from IndexedDB as CACHED on load, so a
 * refresh (online or offline) keeps showing the last known risk instead
 * of resetting to UNKNOWN until the next tap. Best-effort: any failure
 * leaves the normal tap-to-detect flow untouched.
 */
async function restoreCachedRisk() {
  try {
    const stored = await getStoredGridCellRisk();
    if (!stored || !hasRiskLevel(stored.payload)) {
      return;
    }
    const cached = markPointRiskCached(stored.payload, stored.savedAt);
    applyPayload(cached, stored.coords?.lat ?? null, stored.coords?.lon ?? null);
    render();
  } catch {
    // Cache restore is best-effort only.
  }
}

function boot() {
  // Ask the browser to treat this origin's storage (Cache Storage shell +
  // IndexedDB snapshots) as persistent: without it Chrome *may* evict
  // both under storage pressure for a rarely used site. Best-effort —
  // the browser grants it by heuristic (installed PWA, engagement) and
  // resolving false just means "evictable", never an error.
  if (navigator.storage && typeof navigator.storage.persist === 'function') {
    navigator.storage
      .persist()
      .then((granted) => {
        if (granted) {
          console.log('SafeGrid: persistent storage granted');
        }
      })
      .catch(() => {});
  }

  if (SW_REGISTRATION_ENABLED && 'serviceWorker' in navigator) {
    const register = () => {
      navigator.serviceWorker
        .register('/service-worker.js', { type: 'module' })
        .catch((error) => {
          console.error('Service worker registration failed:', error);
        });
    };

    if (document.readyState === 'complete') {
      register();
    } else {
      window.addEventListener('load', register);
    }
  }

  document.querySelectorAll('.nav-btn').forEach((button) => {
    button.addEventListener('click', () => switchView(button.dataset.view));
  });

  const homeDetect = $('btn-detect-location-home');
  const mapDetect = $('btn-detect-location');
  const sosDetect = $('btn-detect-location-sos');
  if (homeDetect) {
    homeDetect.addEventListener('click', detectLocation);
  }
  if (mapDetect) {
    mapDetect.addEventListener('click', detectLocation);
  }
  if (sosDetect) {
    sosDetect.addEventListener('click', detectLocation);
  }

  const sosCta = $('sos-cta');
  if (sosCta) {
    sosCta.addEventListener('click', () => switchView('sos'));
  }

  const guidelinesCta = $('guidelines-cta');
  if (guidelinesCta) {
    guidelinesCta.addEventListener('click', () => switchView('guidelines'));
  }

  const copyBtn = $('copy-gps-btn');
  if (copyBtn) {
    copyBtn.addEventListener('click', copyGps);
  }

  const smsLink = $('share-sms-link');
  if (smsLink) {
    smsLink.addEventListener('click', (event) => {
      if (smsLink.getAttribute('aria-disabled') === 'true') {
        event.preventDefault();
      }
    });
  }

  const printBtn = $('btn-print-guidelines');
  if (printBtn) {
    printBtn.addEventListener('click', () => {
      // <details> content is not rendered when closed; open everything for
      // the printed sheet, then restore the user's state.
      const details = Array.from(document.querySelectorAll('.guide-card details'));
      const opened = details.filter((item) => !item.open);
      opened.forEach((item) => {
        item.open = true;
      });

      const restore = () => {
        opened.forEach((item) => {
          item.open = false;
        });
        window.removeEventListener('afterprint', restore);
      };
      window.addEventListener('afterprint', restore);
      window.print();
    });
  }

  initGuidelines();

  window.addEventListener('online', () => {
    state.online = true;
    if (mapInstance) {
      setMapOnlineState(mapInstance, true);
    }
    setHidden($('map-offline-notice'), true);
    render();
  });

  window.addEventListener('offline', () => {
    state.online = false;
    if (mapInstance) {
      setMapOnlineState(mapInstance, false);
    }
    setHidden($('map-offline-notice'), false);
    render();
  });

  void restoreCachedRisk();

  switchView('home');
  render();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot);
} else {
  boot();
}
