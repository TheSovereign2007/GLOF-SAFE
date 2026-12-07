# GLOF-SAFE — integrated backend + frontend

```
GLOF-SAFE-lean/
├── backend/    FastAPI API (+ auth, serves the frontend at /app)
├── ml/         risk model + anomaly detector
└── frontend/   index.html  (single file, no build step)
```

## Run (one command)
```bash
cd backend
python -m venv venv && venv\Scripts\activate      # Linux/Mac: source venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```
Open **http://127.0.0.1:8000/app/** → click **⚡ Quick demo login**.

> Copy your existing `backend/data/dem/` folder (the .hgt/.tif tiles) into this project —
> it is not included here because of its size. Without it, DEM inundation endpoints will report missing tiles.

## What's in the frontend
- Login, register and one-click demo login (JWT, `/auth/*`)
- Light/dark mode + 4 colour palettes (Ocean, Aurora, Sunset, Violet), remembered per browser
- Overview dashboard: risk counts, map, ranked lakes, per-lake deep-dive popup
- 40 tools, one per backend endpoint, grouped in the sidebar with search:
  Core, Satellite, Flood & impact, Advanced hazards, Response & recovery, Climate, Modules 1–8
- Any result can be switched to raw JSON; every error is shown inline

Set `GLOF_SECRET` (env var) before deploying. Satellite, WorldPop and routing tools need internet.

## Public link (deploy)
GitHub only stores the code. To get a public URL, deploy the repo on Render / Railway:
- Root directory: `backend`  ·  Build: `pip install -r requirements.txt`
- Start: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Env var: `GLOF_SECRET` = any long random string
- Public link: `https://<your-service>.onrender.com/app/`

## Alert Center (new)
- 🔔 bell in the top bar (unread badge, pop-up on new alerts, refreshes every 30 s)
- Sidebar → **Alert Center**: send an alert for any lake, preview the message, scan all lakes and auto-alert HIGH/CRITICAL ones, manage recipients, view history
- Backend: `backend/notifications_api.py` → `/notifications/log | recipients | send | auto-scan`
- SMS is still the prototype "NOTIFICATION_QUEUED" sender; plug a real provider into `notification_service.py`.

## v2 premium UI
- Larger, responsive scale; glass-style cards, animated gradients, dark by default (light mode + 4 palettes)
- Sidebar simplified to 6 items: Overview, Alert Center, Monitoring & Data, Flood & Impact, Response & Recovery, AI Modules
- Each section opens a card grid of tools; the header search finds any of the 40 tools instantly

## v3 — two portals (Citizen & Government)
Choose the side on the login page.

| | Citizen portal | Government portal |
|---|---|---|
| Home | Safety status for your nearest lake + what-to-do steps | Overview: stats, map, risk distribution, citizen reports |
| Alerts | Read official alerts, subscribe for SMS | Alert Center: send, scan & auto-alert, manage recipients |
| Tools | Evacuation help, report a hazard, fact-check rumours, safety guide | All 40 analysis tools, lake registration |

- Government sign-up needs an access code: env var `GLOF_GOV_CODE` (default `GOV-2026-DEMO` — **change it**).
- `⚡ Quick demo` logs in as a demo Citizen or demo Officer. Set `GLOF_DEMO_GOV=0` to disable the government demo in production.
- Enforced on the backend: sending alerts, auto-scan, listing recipients and registering lakes require a government account.
- Existing databases are upgraded automatically (a `role` column is added to `users`).

## v4 — Incident photo reports with automatic verification
**Citizen → Report an Incident:** upload a photo + description + location. The backend (`photo_verifier.py`) scores it 0–100:
camera timestamp vs now, photo GPS vs the reported place and nearest monitored lake, camera make/model, editing / AI-generator
tags, exact or near-duplicate images (re-used photos), resolution, and whether the text describes a known hazard.
Verdict: Looks genuine (≥70) · Needs review (40–69) · Suspicious (<40). Serious failures (edited, duplicate, old/future date, wrong place) cap the score.

**Government → Incident Reports:** photo, full check list, ✔ Verify / ✖ Reject (with reason) / 📣 Send alert for the nearest lake.
A badge on the sidebar shows pending reports. Citizens see only the verdict, tips and the officer's decision.

**Limits (be upfront in your demo):** this is heuristic, not proof. EXIF data can be faked, and WhatsApp/screenshots strip it
(these get "Needs review", not "Fake"). It does not analyse what is *in* the picture. A human officer makes the final decision.
Photos are saved in `backend/uploads/`. Run `pip install -r requirements.txt` again (adds Pillow).

## v5 — Government portal organised by disaster phase
Sidebar: Overview · **Pre-Disaster** · **Present (Live)** · **Post-Disaster**. Every module sits inside a phase (a step bar at the top jumps between phases):
- **Pre-Disaster** — lake inventory, satellite monitoring, risk assessment (M1, M2), exposure & vulnerability (M6), climate & forecasting (M9), flood modelling & evacuation planning
- **Present (Live)** — Command centre (Alert Center, Incident Reports), live monitoring (sensors, river, M3), decision support (M4 Bayesian, unified warning, fact checks), warnings & dispatch (alerts, CAP, sirens, routes), crowd intelligence (M5)
- **Post-Disaster** — damage assessment (M7, M8), recovery management, route re-planning, review & learning
A module can appear in more than one phase (e.g. evacuation route). The header search still finds any tool instantly.
