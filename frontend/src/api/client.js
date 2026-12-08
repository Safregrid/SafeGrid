/**
 * SafeGrid backend API client.
 * Person 3 owns this file.
 * Person 4's Service Worker will intercept these fetch calls for caching.
 *
 * All API calls go through this module — do not inline fetch() calls
 * in UI components.
 */

/**
 * API prefix, including the "/api" path.
 *
 * Default "/api" assumes the frontend is served from the same origin as
 * the backend — true for `npm run dev`/`preview` (Vite proxy) and for the
 * production deployment, where FastAPI serves the built frontend itself
 * (see backend/app/main.py, docs/DEPLOY.md). That same-origin default is
 * what keeps the service worker's offline caching working unchanged.
 *
 * Set VITE_API_BASE_URL only when the API lives on a different origin
 * (e.g. a future app-shell wrapper), to the full prefix:
 *   VITE_API_BASE_URL=https://api.example.org/api
 */
const configuredBaseUrl = import.meta.env?.VITE_API_BASE_URL;
const BASE_URL = (
  typeof configuredBaseUrl === "string" && configuredBaseUrl.trim()
    ? configuredBaseUrl.trim()
    : "/api"
).replace(/\/+$/, "");

/**
 * Fetches active hazards from the backend.
 * Contract: returns { is_live: boolean, hazards: Hazard[] }
 * Throws on network failure without falling back to local mocks.
 */
export async function fetchHazards() {
  const response = await fetch(`${BASE_URL}/hazards`);
  if (!response.ok) {
    throw new Error(`Failed to fetch hazards: ${response.status}`);
  }
  const data = await response.json();
  return {
    is_live: Boolean(data?.is_live),
    hazards: Array.isArray(data?.hazards) ? data.hazards : []
  };
}

/**
 * Fetches GeoJSON risk zones from the backend.
 * Returns GeoJSON FeatureCollection.
 * Throws on failure (e.g. 404 stub) without fabricating data.
 */
export async function fetchRiskZones() {
  const response = await fetch(`${BASE_URL}/risk-zones`);
  if (!response.ok) {
    throw new Error(`Failed to fetch risk zones: ${response.status}`);
  }
  return await response.json();
}

/**
 * Fetches risk assessment at a specific coordinate from the regional grid.
 * Contract: GET /api/risk?lat=&lon= -> { in_coverage, reason, risk_level, ... }
 * Throws on failure without fabricating or guessing a zone.
 */
export async function fetchRiskAtPoint(lat, lon) {
  const response = await fetch(`${BASE_URL}/risk?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
  if (!response.ok) {
    throw new Error(`Failed to fetch risk at point: ${response.status}`);
  }
  return await response.json();
}
