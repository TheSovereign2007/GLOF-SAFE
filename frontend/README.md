# GLOF-SAFE Frontend
Single-file app, no build step.
1. Backend: `cd backend && uvicorn main:app --reload --port 8000`
2. Frontend: `cd frontend && python -m http.server 5173` → open http://localhost:5173
(Port 5173 matches the CORS setting in backend/main.py. Set `GLOF_SECRET` env var for production.)
