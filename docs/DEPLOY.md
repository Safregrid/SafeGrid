# SafeGrid — Deployment (single-origin production)

> Status: **IMPLEMENTED** 2026-12-07. How the PWA + API run as one
> installable Android app: FastAPI serves the built frontend and `/api`
> from the **same HTTPS origin**, Caddy terminates TLS in front of it,
> and SQLite lives on a persistent volume.

---

## Why this shape

SafeGrid is not "installed" on the phone — the phone only ever loads a
web page and calls an API. Three properties of this codebase pick the
deployment shape:

1. **The scheduler must stay awake.** `backend/app/main.py` runs the
   regional grid refresh every `grid_run_minutes` (120) inside the
   process lifespan, and cells go stale after the 3 h TTL. A free-tier
   PaaS instance that sleeps after 15 idle minutes silently stops
   refreshing the grid (on-demand scoring in `/api/risk` papers over
   individual asks, but cold starts make for a bad demo and a worse
   emergency tool). So: **one always-on instance, exactly one worker.**
   A second uvicorn worker would run a second scheduler and contend
   for the one SQLite writer.
2. **SQLite needs a disk that survives deploys.** `SAFEGRID_DB_PATH`
   points at a volume (`/data/safegrid.db` in the image); rebuilding
   the image never touches the `safegrid-data` volume.
3. **Android requires HTTPS for everything that matters.** Install
   prompt, service worker and `navigator.geolocation` are only
   available in secure contexts. `http://<lan-ip>:5173` on a phone is
   not one, which is why "it works on my laptop" never transferred.

The reference deployment is therefore a **small always-on VM running
Docker Compose with Caddy** (automatic Let's Encrypt certificates).
The same `Dockerfile` also runs unchanged on a container PaaS
(Fly.io/Render/Railway) — attach a volume at `/data`, set `PORT` (the
image honours it), and keep a minimum of one running machine so the
scheduler can do its job.

```
Android Chrome ──HTTPS──► Caddy ──► safegrid container (uvicorn, 1 worker)
                                      ├── /            frontend/dist (PWA)
                                      ├── /service-worker.js, /manifest.webmanifest
                                      └── /api/*, /health  FastAPI
                                            └── SQLite on volume /data
```

## Local smoke test (no domain needed)

```bash
docker build -t safegrid:local .
docker run --rm -p 8000:8000 -v safegrid-smoke:/data safegrid:local
# http://localhost:8000  (localhost IS a secure context, so install,
# service worker and GPS all work in desktop Chrome for the test)
```

Without Docker, the same single-origin behaviour works from a checkout
(the default `FRONTEND_DIST_DIR` resolves to `frontend/dist`):

```bash
cd frontend && npm ci && npm run build
cd ../backend && uvicorn app.main:app   # serves UI + /api on :8000
```

If `frontend/dist` is absent the backend logs a warning and serves the
API only — backend development and CI are unaffected.

## Academic demo mode (laptop as the server)

For a classroom demo there is no need to provision anything: run the
single-origin server on a laptop and put the phone on the same network.

```bash
cd frontend && npm ci && npm run build    # once; rebuild after UI changes
cd ../backend && uvicorn app.main:app --host 0.0.0.0 --port 8000
# phone (same Wi-Fi/hotspot):  http://<laptop-lan-ip>:8000
# LAN IP:  ipconfig getifaddr en0   (macOS)   |   hostname -I   (Linux)
```

`--host 0.0.0.0` binds all interfaces; the default `127.0.0.1` would
only answer on the laptop itself. Allow incoming connections for
Python/uvicorn if the OS firewall prompts. Two demo gotchas: college
Wi-Fi often enables AP/client isolation, which blocks phone→laptop
traffic even on the "same" network — a phone hotspot the laptop joins
(or vice versa) is the reliable fallback; and find the IP *after*
joining that network, since it changes per network.

**Plain-HTTP LAN limits:** the UI, API and map tiles work, but Android
Chrome treats `http://<lan-ip>` as insecure, so there is **no
"Install app" prompt, no offline service worker, and no GPS**
(Detect Location needs a secure context). Pick one for demo day:

- **HTTPS tunnel (recommended):** `cloudflared tunnel --url http://localhost:8000`
  gives a public `https://…trycloudflare.com` URL with valid TLS — install,
  offline and GPS all work. URL changes on restart; reinstall the PWA
  after restarting. Laptop needs internet.
- **USB port forwarding:** with USB debugging enabled,
  `adb reverse tcp:8000 tcp:8000`, then open `http://localhost:8000` on
  the phone — `localhost` counts as secure, so everything works over
  the cable. Map tiles still load from the phone's internet connection.
- **Chrome flag (own phone only):** `chrome://flags` →
  *Insecure origins treated as secure* → add the LAN origin. This does
  nothing for an examiner's phone; don't rely on it as the plan.

### Permanent demo URL (no random subdomain every restart)

A quick tunnel's URL changes on every restart, and the installed PWA
is tied to its origin — so each new URL means reinstalling. Two ways
to a fixed address; the server (uvicorn) must still be running either
way:

- **₹0, no domain — ngrok static domain:** a free ngrok account reserves
  one `*.ngrok-free.app` domain permanently. `brew install ngrok`,
  `ngrok config add-authtoken <token-from-dashboard>`, then
  `ngrok http --domain=<your-static-domain>.ngrok-free.app 8000`.
  Caveats: ngrok's first-visit warning page per browser and free-tier
  session limits. The token is a secret — never commit or share it.
- **Named Cloudflare tunnel (cleanest, needs a domain):** a domain
  registered/pointed at Cloudflare (typically a few hundred rupees a
  year for a promo TLD — the domain *registration* is the only paid
  part; the tunnel is free). `cloudflared tunnel create safegrid`,
  `cloudflared tunnel route dns safegrid safegrid.<domain>`, a config
  like `deploy/cloudflared.example.yml` in `~/.cloudflared/config.yml`,
  then `cloudflared tunnel run safegrid`. Same URL forever, no warning
  interstitial, installed PWA survives restarts.

## Server deployment (VPS + Compose)

1. **Provision** an Ubuntu VM (1–2 GB RAM is plenty) and install Docker
   with Compose (`curl -fsSL https://get.docker.com | sh`).
2. **Point DNS at it:** create an `A` record for your domain
   (e.g. `safegrid.example.org`) with the VM's public IP, and make sure
   ports 80/443 are reachable from the internet. Caddy needs both to
   obtain and renew the certificate.
3. **Deploy:**

   ```bash
   git clone <repo> safegrid && cd safegrid
   cp .env.example .env      # set DOMAIN=... (the only required value)
   docker compose up -d --build
   docker compose logs -f app   # expect a grid refresh on startup
   curl https://<your-domain>/health  # {"status":"ok"}
   ```

4. **Install on Android:** open `https://$DOMAIN` in Chrome →
   ⋮ → **Install app**. Grant location when asked; the header pill
   should read `LIVE` after a Detect Location tap. Airplane-mode test:
   the last risk answer is served labelled `CACHED` with its timestamp
   (see `docs/OFFLINE.md`) — never a guessed level.

## Split free-tier deployment (Vercel frontend + Render backend)

Zero-cost demo hosting that keeps the single-origin deployment above as
the production shape. The frontend is a static site, so it sits on Vercel's
CDN (never sleeps, no instance-hours); only the FastAPI backend runs on
Render's free tier, where it sleeps after ~15 idle minutes and wakes on
the next request (~1 min). `render.yaml` (repo root) defines that backend
service; `vercel.json` (repo root) points Vercel at `frontend/`.

1. **Vercel first.** Import this repo and deploy once *without* any env
   vars — the shell loads, API calls fail (expected at this stage). Leave
   the Root Directory at the repo root: `vercel.json` already builds
   `frontend/` (`npm ci` + `npm run build` → `frontend/dist`). Do not
   *also* set Root Directory to `frontend/`. Note your domain,
   e.g. `safegrid.vercel.app`.
2. **Render backend.** Dashboard → New → Blueprint → this repo. When
   prompted, set `ALLOWED_ORIGINS` to the exact Vercel origin, no trailing
   slash (`https://safegrid.vercel.app`). Plain or comma-separated values
   both parse. Note the service URL, e.g.
   `https://safegrid-api.onrender.com`.
3. **Point the frontend at the API.** In Vercel → Settings → Environment
   Variables set `VITE_API_BASE_URL` (Production) to
   `https://<render-service>/api`, then **redeploy** — the value is baked
   in at build time (`frontend/src/api/client.js`). Verify: open the
   Vercel URL, Detect Location, header pill reads `LIVE`.
4. **Uptime bot.** One UptimeRobot HTTP(s) monitor on
   `https://<render-service>/health` at the free 5-minute interval keeps
   the backend awake. Render free gives 750 instance-hours/workspace/month
   *shared across services*: one 24/7 service uses ~720–744, so a second
   always-pinged service in the same workspace exhausts both mid-month.
   Chosen arrangement for the joint demo: SafeGrid's bot **on**, the other
   project's (Hackoasis/ProtocolZero) bot **paused** — that backend sleeps
   and wakes on its first request during its own demo slot (~1 min wait,
   acceptable). Check Dashboard → Usage if either service looks suspended.

Free-tier caveats, all demo-acceptable: the SQLite file lives on the
ephemeral filesystem and is wiped on spin-down/restart/redeploy — the
startup grid refresh and on-demand scoring in `GET /api/risk` rebuild what
a session needs, but no history persists between sleeps. Pre-warm by
opening `/health` (or leaving the bot on) 5–10 minutes before presenting;
the first request after a sleep pays the ~1-minute wake. Offline behaviour
is same-origin by *pathname*, so split-origin API caching in the service
worker still matches `/api/...` — verify with the airplane-mode test on
the real phone after deploying.

## Updating

```bash
git pull
docker compose up -d --build   # rebuilds frontend + backend image
```

The `safegrid-data` volume (SQLite) and the Caddy certificate volume
are untouched by rebuilds. Frontend changes reach installed PWAs via
the service worker's `autoUpdate` on the next visit.

Backup the database (stop first for a consistent file):

```bash
docker compose stop app
docker run --rm -v safegrid-data:/data -v "$PWD":/backup alpine \
  tar czf /backup/safegrid-$(date +%F).tgz -C /data .
docker compose start app
```

## Configuration

| Variable | Where | Meaning |
|---|---|---|
| `DOMAIN` | Compose `.env` | Public HTTPS domain Caddy serves. Required. |
| `PORT` | Container env (PaaS) | Listen port. Default `8000`. |
| `SAFEGRID_DB_PATH` | Container env | SQLite file. Image default `/data/safegrid.db`. |
| `FRONTEND_DIST_DIR` | Container env | Built frontend dir. Image default `/app/frontend/dist`; unset resolves to `<repo>/frontend/dist`. |
| `SERVE_FRONTEND` | Backend env | `false` forces API-only mode. Default `true`. |
| `ALLOWED_ORIGINS` | Backend env | CORS origins for a split-origin frontend. Unused same-origin; Compose sets it to `https://$DOMAIN`. |
| `VITE_API_BASE_URL` | Frontend build arg | Full API prefix for a split-origin build, e.g. `https://api.example.org/api`. Unset = same-origin `/api`. Baked in at build time. |

## Troubleshooting

- **No "Install app" prompt on Android** — the page must be HTTPS,
  served with a manifest containing 192px/512px icons (now in
  `frontend/public/icons/`) and a live service worker. Check
  `https://$DOMAIN/manifest.webmanifest` and that Chrome is not serving
  a stale cached shell (the SW is served `no-cache`).
- **GPS stays "pending"** — `navigator.geolocation` needs a secure
  context and the browser's location permission. A LAN IP over plain
  HTTP will never work; use the real domain.
- **Grid reads stale** — check `docker compose logs app` for scheduler
  errors; confirm only one instance/worker is running.
- **CORS errors in a split deployment** — set `ALLOWED_ORIGINS` to the
  exact frontend origin and rebuild the frontend with
  `VITE_API_BASE_URL=<api origin>/api`.

## Limits

- Academic prototype, not a certified warning service (see `README.md`).
- Single instance only: the scheduler and SQLite writer assume one
  process. Do not scale replicas without replacing SQLite.
- `/api/risk` scores unscored squares on demand; rate-limit it before
  any genuinely public deployment (see `docs/API.md`).

## Change log

| Date | Change | Author |
|---|---|---|
| 2026-12-07 | Single-origin production deployment: FastAPI serves `frontend/dist` (API-only fallback when absent), PWA icons added, `VITE_API_BASE_URL` for split-origin builds, `SAFEGRID_DB_PATH` for volume-backed SQLite, multi-stage `Dockerfile` + Compose/Caddy reference deployment | Person 1 |
| 2026-12-08 | Split free-tier demo deployment: root `vercel.json` (frontend-only build) + `render.yaml` Blueprint (`SERVE_FRONTEND=false`, `/health` check) with UptimeRobot keep-alive guidance for the shared 750h allowance; fix `ALLOWED_ORIGINS` parsing to accept the plain/comma-separated forms `docker-compose.yml` and `backend/.env.example` already used (previously crashed `Settings()` at import) | Person 1 |
