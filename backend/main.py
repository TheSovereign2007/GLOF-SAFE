from fastapi.middleware.cors import CORSMiddleware
from sensor_simulator import get_sensor_data
from fastapi import FastAPI, Depends
from sqlalchemy.orm import Session
from pydantic import BaseModel

from database import engine, get_db
from models import Base, GlacialLake
from auth_api import require_gov
from pathlib import Path
import sys
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent / 'ml'))
from anomaly_detector import detect_anomaly


# Allow importing the ML module from ../ml
sys.path.append(str(Path(__file__).resolve().parent.parent / "ml"))

from risk_model import calculate_risk_score


Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="GLOF-SAFE API",
    description="GLOF Early Warning & Disaster Response System",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- Schemas ----------

class LakeCreate(BaseModel):
    name: str
    latitude: float
    longitude: float
    area_km2: float
    water_level_m: float
    risk_level: str = "Low"


class RiskRequest(BaseModel):
    water_level: float
    lake_area: float
    seismic_value: float
    water_level_change: float


# ---------- Basic Routes ----------

@app.get("/")
def root():
    return {
        "project": "GLOF-SAFE",
        "status": "running",
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
    }


# ---------- Lake APIs ----------

@app.get("/lakes")
def get_lakes(db: Session = Depends(get_db)):
    lakes = db.query(GlacialLake).all()

    return [
        {
            "id": lake.id,
            "name": lake.name,
            "latitude": lake.latitude,
            "longitude": lake.longitude,
            "area_km2": lake.area_km2,
            "water_level_m": lake.water_level_m,
            "risk_level": lake.risk_level,
        }
        for lake in lakes
    ]


@app.post("/lakes")
def create_lake(
    lake: LakeCreate,
    db: Session = Depends(get_db),
    user=Depends(require_gov),
):
    new_lake = GlacialLake(
        name=lake.name,
        latitude=lake.latitude,
        longitude=lake.longitude,
        area_km2=lake.area_km2,
        water_level_m=lake.water_level_m,
        risk_level=lake.risk_level,
    )

    db.add(new_lake)
    db.commit()
    db.refresh(new_lake)

    return {
        "message": "Glacial lake added successfully",
        "lake": {
            "id": new_lake.id,
            "name": new_lake.name,
            "latitude": new_lake.latitude,
            "longitude": new_lake.longitude,
            "area_km2": new_lake.area_km2,
            "water_level_m": new_lake.water_level_m,
            "risk_level": new_lake.risk_level,
        },
    }


# ---------- ML Risk Scoring ----------

@app.post("/risk-score")
def risk_score(request: RiskRequest):
    result = calculate_risk_score(
        water_level=request.water_level,
        lake_area=request.lake_area,
        seismic_value=request.seismic_value,
        water_level_change=request.water_level_change,
    )

    return result
import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parent.parent / 'ml'))
from anomaly_detector import detect_anomaly
    
@app.post("/sensor/anomaly")
def sensor_anomaly(
    water_level: float,
    previous_water_level: float,
    seismic_value: float
):
    return detect_anomaly(
        water_level=water_level,
        previous_water_level=previous_water_level,
        seismic_value=seismic_value,
    )

from sensor_api import save_sensor_reading
    
@app.post("/sensor/reading")
def save_reading(
    lake_id: int,
    water_level: float,
    seismic_value: float
):
    reading = save_sensor_reading(
        lake_id=lake_id,
        water_level=water_level,
        seismic_value=seismic_value
    )

    return {
        "message": "Sensor reading saved",
        "reading": {
            "id": reading.id,
            "lake_id": reading.lake_id,
            "water_level": reading.water_level,
            "seismic_value": reading.seismic_value,
            "timestamp": reading.timestamp
        }
    }




@app.get("/sensors")
def get_sensors():
    return get_sensor_data()

from risk_engine import calculate_risk

@app.get("/risk")
def get_risk():
    sensor = get_sensor_data()

    risk = calculate_risk(
        sensor["water_level_m"],
        sensor["water_change_m"],
        sensor["seismic_activity"]
    )

    return {
        **sensor,
        **risk
    }

import math
from typing import Optional
from fastapi import Query


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = (
        math.sin(dp / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))


RISK_SCORE_MAP = {
    "CRITICAL": 90.0,
    "HIGH": 72.0,
    "MODERATE": 48.0,
    "MEDIUM": 48.0,
    "LOW": 20.0,
}


def calculate_lake_base_risk(lake: GlacialLake) -> tuple[float, str]:
    """Step 1: Calculate actual source risk score (0-100) and base level from lake metrics."""
    level = (lake.risk_level or "LOW").strip().upper()
    if level == "MEDIUM":
        level = "MODERATE"
    base_score = RISK_SCORE_MAP.get(level, 20.0)

    # Adjust slightly with area and water level so larger/deeper lakes carry higher source weight
    area_bonus = min(max((lake.area_km2 or 0.0) * 1.5, 0.0), 6.0)
    level_bonus = min(max(((lake.water_level_m or 0.0) - 40.0) * 0.1, 0.0), 4.0)
    score = round(min(100.0, base_score + area_bonus + level_bonus), 1)

    if score >= 85:
        return score, "CRITICAL"
    if score >= 65:
        return score, "HIGH"
    if score >= 40:
        return score, "MODERATE"
    return score, "LOW"


def calculate_local_severity(base_risk: str, base_score: float, distance_km: float) -> tuple[float, str]:
    """Step 2: Apply corridor distance decay to get location-specific severity."""
    # Smooth distance decay factor (closer settlements experience higher surge severity)
    decay = max(0.35, 1.0 - (distance_km / 140.0))
    local_score = round(base_score * decay, 1)

    level = base_risk.upper()
    if level == "CRITICAL":
        if distance_km <= 20:
            return local_score, "CRITICAL"
        if distance_km <= 55:
            return local_score, "HIGH"
        return local_score, "MODERATE"
    if level == "HIGH":
        if distance_km <= 15:
            return local_score, "HIGH"
        if distance_km <= 40:
            return local_score, "MODERATE"
        return local_score, "LOW"
    if level == "MODERATE":
        return local_score, ("MODERATE" if distance_km <= 30 else "LOW")
    return local_score, "LOW"


@app.get("/corridor-status")
def get_corridor_status(
    river: str = Query(..., description="Specific river corridor or lake/valley keyword"),
    lat: float = Query(..., description="Downstream town latitude"),
    lon: float = Query(..., description="Downstream town longitude"),
    db: Session = Depends(get_db),
):
    all_lakes = db.query(GlacialLake).all()
    normalized_river = river.replace("\u2013", "-").replace("\u2014", "-")
    keywords = [part.strip().lower() for part in normalized_river.split("-") if part.strip()]

    corridor_lakes = [
        lake
        for lake in all_lakes
        if any(kw in (lake.name or "").lower() for kw in keywords)
    ]

    if not corridor_lakes:
        corridor_lakes = [
            lake
            for lake in all_lakes
            if haversine_km(lake.latitude, lake.longitude, lat, lon) <= 80.0
        ]

    if not corridor_lakes:
        return {
            "status": "LIVE",
            "river": river,
            "monitored_lakes_count": 0,
            "risk_score": 0.0,
            "local_severity_score": 0.0,
            "alert_level": "LOW",
            "action": "NORMAL",
            "trigger_lake": None,
            "distance_km": None,
            "eta_minutes": None,
        }

    rank = {"LOW": 1, "MODERATE": 2, "HIGH": 3, "CRITICAL": 4}
    highest_level = "LOW"
    best_base_score = 0.0
    best_local_score = 0.0
    trigger_lake = None
    best_dist = None

    for lake in corridor_lakes:
        dist_km = round(haversine_km(lake.latitude, lake.longitude, lat, lon), 1)
        base_score, base_risk = calculate_lake_base_risk(lake)
        local_score, local_severity = calculate_local_severity(base_risk, base_score, dist_km)

        if (
            rank.get(local_severity, 1) > rank.get(highest_level, 1)
            or (
                rank.get(local_severity, 1) == rank.get(highest_level, 1)
                and local_score > best_local_score
            )
        ):
            highest_level = local_severity
            best_base_score = base_score
            best_local_score = local_score
            trigger_lake = lake.name
            best_dist = dist_km

    eta_minutes = round(best_dist * 4.5) if best_dist is not None else None

    # Step 3: Decide citizen action from calculated local severity
    action_map = {
        "CRITICAL": "EVACUATE_NOW",
        "HIGH": "PREPARE_EVACUATION",
        "MODERATE": "WATCH",
        "LOW": "NORMAL",
    }

    return {
        "status": "LIVE",
        "river": river,
        "monitored_lakes_count": len(corridor_lakes),
        "risk_score": best_base_score,
        "local_severity_score": best_local_score,
        "alert_level": highest_level,
        "action": action_map[highest_level],
        "trigger_lake": trigger_lake,
        "distance_km": best_dist,
        "eta_minutes": eta_minutes,
    }

import requests as _http_requests


def fetch_live_corridor_weather(lat: float, lon: float) -> dict:
    """Fetch real weather/rainfall/temperature from Open-Meteo with safe fallback."""
    try:
        resp = _http_requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": round(lat, 4),
                "longitude": round(lon, 4),
                "current": "temperature_2m,precipitation,rain,wind_speed_10m",
                "hourly": "precipitation",
                "forecast_days": 1,
            },
            timeout=4,
        )
        resp.raise_for_status()
        payload = resp.json()
        cur_w = payload.get("current") or {}
        precip_list = (payload.get("hourly") or {}).get("precipitation") or []
        rain_24h_mm = round(sum(float(x or 0.0) for x in precip_list[:24]), 1)
        temp_c = cur_w.get("temperature_2m")
        precip_now_mm = cur_w.get("precipitation", cur_w.get("rain", 0.0))
        return {
            "source": "REAL",
            "provider": "Open-Meteo Live Weather API",
            "temperature_c": temp_c,
            "precipitation_mm": precip_now_mm,
            "rain_24h_mm": rain_24h_mm,
        }
    except Exception as exc:
        return {
            "source": "SIMULATED_FALLBACK",
            "provider": "Cached/Estimated Corridor Weather",
            "temperature_c": 9.5,
            "precipitation_mm": 0.0,
            "rain_24h_mm": 4.2,
            "fallback_reason": str(exc)[:80],
        }


@app.get("/corridor-explain")
def get_corridor_explain(
    river: str = Query(...),
    lat: float = Query(...),
    lon: float = Query(...),
    db: Session = Depends(get_db),
):
    status = get_corridor_status(river=river, lat=lat, lon=lon, db=db)
    weather = fetch_live_corridor_weather(lat=lat, lon=lon)

    lake_obj = None
    if status.get("trigger_lake"):
        lake_obj = (
            db.query(GlacialLake)
            .filter(GlacialLake.name == status["trigger_lake"])
            .first()
        )

    factors = []
    if lake_obj:
        factors.append({
            "factor": "Upstream Lake Metrics",
            "detail": f"{lake_obj.name}: area {lake_obj.area_km2} km², water level {lake_obj.water_level_m} m, base risk {lake_obj.risk_level}",
            "provenance": "SIMULATED",
            "badge": "DB / Simulated Telemetry",
        })

    if status.get("distance_km") is not None:
        factors.append({
            "factor": "Corridor Distance & Surge Decay",
            "detail": f"{status['distance_km']} km downstream (local severity {status['local_severity_score']}, ETA ~{status['eta_minutes']} min)",
            "provenance": "SIMULATED",
            "badge": "Haversine / Decay Model",
        })

    rain_val = weather.get("rain_24h_mm", 0.0)
    temp_val = weather.get("temperature_c")
    weather_prov = "REAL" if weather.get("source") == "REAL" else "SIMULATED"
    weather_badge = "REAL · Open-Meteo" if weather_prov == "REAL" else "SIMULATED · Fallback"
    factors.append({
        "factor": "24h Rainfall & Air Temp",
        "detail": f"{rain_val} mm/24h rain · {temp_val}°C at corridor coordinates",
        "provenance": weather_prov,
        "badge": weather_badge,
    })

    return {
        "alert_level": status["alert_level"],
        "action": status["action"],
        "trigger_lake": status["trigger_lake"],
        "local_severity_score": status["local_severity_score"],
        "weather": weather,
        "factors": factors,
    }

from disaster_simulator import simulate_flood

@app.get("/simulate")
def simulate(
    water_level_increase: float = 2,
    population: int = 10000
):
    return simulate_flood(water_level_increase, population)

from evacuation import calculate_evacuation, create_alert

@app.get("/evacuation")
def get_evacuation():
    sensor = get_sensor_data()

    risk = calculate_risk(
        sensor["water_level_m"],
        sensor["water_change_m"],
        sensor["seismic_activity"]
    )

    evacuation = calculate_evacuation(risk["risk_level"])
    alert = create_alert(risk["risk_level"])

    return {
        **risk,
        **evacuation,
        "alert": alert
    }

from advanced_features import (
    historical_trend,
    satellite_damage_assessment,
    verify_misinformation
)

@app.get("/historical")
def get_historical():
    return historical_trend()


@app.get("/verify")
def verify_claim(claim: str):
    return verify_misinformation(claim)

from satellite_api import router as satellite_router

app.include_router(satellite_router)

from satellite_area_api import router as satellite_area_router

app.include_router(satellite_area_router)



from satellite_history_api import router as satellite_history_router
app.include_router(satellite_history_router)

from satellite_ndwi_api import router as satellite_ndwi_router
app.include_router(satellite_ndwi_router)

from flood_api import router as flood_router
app.include_router(flood_router)

from population_api import router as population_router
app.include_router(population_router)

from route_api import router as route_router
app.include_router(route_router)

from alert_api import router as alert_router
app.include_router(alert_router)

from climate_api import router as climate_router
app.include_router(climate_router)

from damage_api import router as damage_router
app.include_router(damage_router)

from misinformation_api import router as misinformation_router
app.include_router(misinformation_router)

from sensor_flow_api import router as sensor_flow_router
app.include_router(sensor_flow_router)

from combined_risk_api import router as combined_risk_router
app.include_router(combined_risk_router)

from recovery_api import router as recovery_router
app.include_router(recovery_router)

from dem_api import router as dem_router
from dashboard_api import router as dashboard_router
app.include_router(dem_router)
app.include_router(dashboard_router)


from risk_summary_api import router as risk_summary_router
app.include_router(risk_summary_router)

from advanced_hazard_api import router as advanced_hazard_router
app.include_router(advanced_hazard_router)

# ---------- Gap-analysis modules (Module 1-9) ----------

from module1_api import router as module1_router
app.include_router(module1_router)

from module2_api import router as module2_router
app.include_router(module2_router)

from module3_api import router as module3_router
app.include_router(module3_router)

from module4_api import router as module4_router
app.include_router(module4_router)

from module5_api import router as module5_router
app.include_router(module5_router)

from module6_api import router as module6_router
app.include_router(module6_router)

from module7_api import router as module7_router
app.include_router(module7_router)

from module8_api import router as module8_router
app.include_router(module8_router)

from module9_api import router as module9_router
app.include_router(module9_router)

# ---------- Auth ----------
from auth_api import router as auth_router
app.include_router(auth_router)


# ---------- Frontend (served at /app so one command runs everything) ----------
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse

_FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
if _FRONTEND.exists():
    app.mount("/app", StaticFiles(directory=str(_FRONTEND), html=True), name="frontend")

    @app.get("/ui", include_in_schema=False)
    def ui_redirect():
        return RedirectResponse("/app/")


# ---------- Alert Center ----------
from notifications_api import router as notifications_router
app.include_router(notifications_router)


# ---------- Incident reports (photo + verification) ----------
from incidents_api import router as incidents_router
app.include_router(incidents_router)
