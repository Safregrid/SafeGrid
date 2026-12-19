# SafeGrid

Pulls public hazard data (Open-Meteo), scores geographic risk on the backend, and renders color-coded zones on an interactive, offline-capable map.

## Pipeline

```text
USGS / Open-Meteo → FastAPI → Normalize → Risk Engine → GeoJSON → PWA (MapLibre)
```

## Stack
- **Backend:** Python 3.11+, FastAPI
- **Frontend:** JS/TS, PWA, MapLibre GL JS
- **Data:** USGS Earthquake API, Open-Meteo

## Team
| Person | Area | Branch |
|---|---|---|
| Rajat B R | Backend / API integration | `feature/backend-api` |
| S Athreya | Risk engine / geospatial | `feature/risk-engine` |
| Suchith N S | Frontend / map | `feature/map-ui` |
| Syed Afroz | Database / offline | `feature/database` |

## Run locally

**Backend** (`http://localhost:8000`, docs at `/docs`)
```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

**Frontend** (`http://localhost:5173`)
```bash
cd frontend
npm install
npm run dev
```

**Docker / single-origin build**
```bash
docker build -t safegrid:local .
docker run --rm -p 8000:8000 -v safegrid-data:/data safegrid:local
```
To test from a phone on the same LAN without Docker, build the frontend (`npm --prefix frontend run build`) and run `uvicorn app.main:app --host 0.0.0.0 --port 8000` in `backend/`. Note that PWA install, GPS, and offline caching require HTTPS (see [DEPLOY.md](./docs/DEPLOY.md)).
