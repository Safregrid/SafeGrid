# SafeGrid

> Disaster preparedness platform that aggregates public hazard data, processes it through a backend risk engine, and communicates geographic risk through an interactive, offline-capable map.

## Core pipeline

```
External APIs (USGS, Open-Meteo)
        ↓
  FastAPI Backend
        ↓
  Data Normalization
        ↓
    Risk Engine
        ↓
     GeoJSON
        ↓
  REST API  ←─── PWA Client (MapLibre)
                      ↓
               🔴 🟡 🟢 Zones
```

## Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11+, FastAPI |
| Frontend | JavaScript/TypeScript, PWA, MapLibre GL JS |
| Hazard data | USGS Earthquake API, Open-Meteo |
| Database | TBD — see [ARCHITECTURE.md](./docs/ARCHITECTURE.md) |
| Version control | Git, GitHub |

## Team ownership

| Person | Subsystem | Branch |
|---|---|---|
| Rajat B R | Backend / API integration | `feature/backend-api` |
| S Athreya | Risk engine / Geospatial processing | `feature/risk-engine` |
| Suchith N S| Frontend / Map | `feature/map-ui` |
| Syed Afroz | Database / Offline | `feature/database` |

## Quick start

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Backend runs at `http://localhost:8000`.  
API docs at `http://localhost:8000/docs`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Frontend runs at `http://localhost:5173`.

### Production (installable Android PWA)

One origin serves the built frontend and the API, so Android Chrome can
install SafeGrid to the home screen (HTTPS provides the install prompt,
the offline service worker and GPS):

```bash
npm --prefix frontend run build   # or just use Docker, below
cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000
# ^ --host 0.0.0.0 reaches it from a phone on the same LAN; install/GPS/
# offline need HTTPS though — see docs/DEPLOY.md, "Academic demo mode".
```

Reference deployment (Docker + Caddy, persistent SQLite volume; the same
image runs on any container host) — see [DEPLOY.md](./docs/DEPLOY.md):

```bash
docker build -t safegrid:local .
docker run --rm -p 8000:8000 -v safegrid-data:/data safegrid:local
```

## Documentation

- [ARCHITECTURE.md](./docs/ARCHITECTURE.md) — system design decisions
- [API.md](./docs/API.md) — backend/frontend contract
- [RISK_MODEL.md](./docs/RISK_MODEL.md) — risk thresholds and justifications *(placeholder)*
- [OFFLINE.md](./docs/OFFLINE.md) — offline strategy *(placeholder)*
- [DEPLOY.md](./docs/DEPLOY.md) — single-origin production deployment & Android install

## Important limitations

SafeGrid is an academic project, not a certified emergency-response system.
It does **not** guarantee disaster prediction, official authority, or life-critical reliability.
Offline mode provides access to previously cached data only — it cannot fetch live data without network connectivity.

## Contributing

See [CONTRIBUTING.md](./docs/CONTRIBUTING.md) *(placeholder)*.
