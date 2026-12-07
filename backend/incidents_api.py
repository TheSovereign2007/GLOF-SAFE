"""Citizen incident reports with photo evidence + automatic authenticity checks.
Citizens submit (photo, text, location); photo_verifier scores it; government reviews.
Photos are stored in backend/uploads/. Images are sent as base64 JSON (no extra dependency)."""
import base64, io, json, uuid
from datetime import datetime
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import Column, Integer, String, Float, DateTime, Text
from sqlalchemy.orm import Session
from PIL import Image

from database import Base, engine, get_db
from models import GlacialLake
from auth_api import User, current_user, require_gov, user_from_token
from photo_verifier import verify_photo
from crowd_intel_gateway import parse_crowd_report

UPLOADS = Path(__file__).resolve().parent / "uploads"
UPLOADS.mkdir(exist_ok=True)
MAX_BYTES = 10 * 1024 * 1024
EXT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


class Incident(Base):
    __tablename__ = "incidents"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, index=True)
    user_name = Column(String, default="")
    message = Column(Text, default="")
    latitude = Column(Float)
    longitude = Column(Float)
    lake_id = Column(Integer, nullable=True)
    lake_name = Column(String, default="")
    lake_distance_km = Column(Float, default=0.0)
    photo_file = Column(String)
    sha256 = Column(String, index=True)
    phash = Column(String, default="")
    taken_at = Column(String, default="")
    trust_score = Column(Integer, default=0)
    verdict = Column(String, default="NEEDS_REVIEW")
    checks = Column(Text, default="[]")
    hazard_tags = Column(String, default="")
    severity = Column(String, default="")
    status = Column(String, default="PENDING")      # PENDING | VERIFIED | REJECTED
    review_note = Column(String, default="")
    submitted_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)
router = APIRouter(prefix="/incidents", tags=["Incident Reports"])


class IncidentIn(BaseModel):
    message: str
    latitude: float
    longitude: float
    photo: str                    # data URL or raw base64
    client_taken_at: str = ""     # ISO time of the file on the device (fallback when EXIF is missing)


class ReviewIn(BaseModel):
    status: str
    note: str = ""


def _full(r):
    return {"id": r.id, "user_name": r.user_name, "message": r.message, "latitude": r.latitude, "longitude": r.longitude,
            "lake_id": r.lake_id, "lake_name": r.lake_name, "lake_distance_km": r.lake_distance_km,
            "taken_at": r.taken_at, "trust_score": r.trust_score, "verdict": r.verdict, "checks": json.loads(r.checks or "[]"),
            "hazard_tags": r.hazard_tags, "severity": r.severity, "status": r.status, "review_note": r.review_note,
            "submitted_at": r.submitted_at.isoformat() + "Z"}


def _mine(r):   # what a citizen may see: verdict + status, not the detailed checks
    return {"id": r.id, "message": r.message, "lake_name": r.lake_name, "trust_score": r.trust_score, "verdict": r.verdict,
            "status": r.status, "review_note": r.review_note, "submitted_at": r.submitted_at.isoformat() + "Z"}


@router.post("")
def submit(p: IncidentIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if len(p.message.strip()) < 5:
        raise HTTPException(400, "Please describe what you saw (at least a few words)")
    try:
        data = base64.b64decode(p.photo.split(",", 1)[-1])
    except Exception:
        raise HTTPException(400, "Photo could not be read")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Photo is larger than 10 MB")
    try:
        probe = Image.open(io.BytesIO(data)); fmt = probe.format; probe.verify()
    except Exception:
        raise HTTPException(400, "That file is not a valid image")
    if fmt not in EXT:
        raise HTTPException(400, "Use a JPEG, PNG or WEBP photo")

    lakes = [(l.id, l.name, l.latitude, l.longitude, l.risk_level) for l in db.query(GlacialLake).all()]
    known = [(r.id, r.sha256, r.phash) for r in db.query(Incident.id, Incident.sha256, Incident.phash).order_by(Incident.id.desc()).limit(1000)]
    try:   # also logs it in the Module-5 crowd reports and gives hazard tags
        parsed = parse_crowd_report(p.message, p.latitude, p.longitude, True)
    except Exception:
        parsed = {}
    tags = parsed.get("matched_hazard_tags", [])
    v = verify_photo(data, p.client_taken_at, p.latitude, p.longitude, lakes, known, tags)

    name = uuid.uuid4().hex + EXT[fmt]
    (UPLOADS / name).write_bytes(data)
    lake = v["lake"] or {}
    row = Incident(user_id=user.id, user_name=user.name, message=p.message.strip(), latitude=p.latitude, longitude=p.longitude,
                   lake_id=lake.get("id"), lake_name=lake.get("name", ""), lake_distance_km=lake.get("distance_km", 0.0),
                   photo_file=name, sha256=v["sha256"], phash=v["phash"], taken_at=v["taken_at"], trust_score=v["score"],
                   verdict=v["verdict"], checks=json.dumps(v["checks"]), hazard_tags=", ".join(tags),
                   severity=str(parsed.get("severity_level", "")))
    db.add(row); db.commit(); db.refresh(row)
    return {"id": row.id, "verdict": row.verdict, "trust_score": row.trust_score, "lake_name": row.lake_name,
            "status": row.status, "tips": [c["tip"] for c in v["checks"] if c.get("tip")]}


@router.get("/mine")
def my_reports(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.query(Incident).filter(Incident.user_id == user.id).order_by(Incident.id.desc()).limit(30).all()
    return [_mine(r) for r in rows]


@router.get("")
def list_incidents(status: str = "", limit: int = 50, db: Session = Depends(get_db), user: User = Depends(require_gov)):
    q = db.query(Incident)
    if status:
        q = q.filter(Incident.status == status.upper())
    return {"pending": db.query(Incident).filter(Incident.status == "PENDING").count(),
            "items": [_full(r) for r in q.order_by(Incident.id.desc()).limit(limit).all()]}


@router.get("/{iid}/photo")
def photo(iid: int, token: str = Query(""), db: Session = Depends(get_db)):
    user = user_from_token(token, db)     # <img> tags cannot send headers, so the token is passed in the URL
    r = db.get(Incident, iid)
    if not r:
        raise HTTPException(404, "Not found")
    if (user.role or "citizen") != "government" and user.id != r.user_id:
        raise HTTPException(403, "Not allowed")
    return FileResponse(UPLOADS / r.photo_file)


@router.post("/{iid}/review")
def review(iid: int, p: ReviewIn, db: Session = Depends(get_db), user: User = Depends(require_gov)):
    status = p.status.upper()
    if status not in ("PENDING", "VERIFIED", "REJECTED"):
        raise HTTPException(400, "status must be PENDING, VERIFIED or REJECTED")
    r = db.get(Incident, iid)
    if not r:
        raise HTTPException(404, "Not found")
    r.status, r.review_note = status, p.note.strip()
    db.commit()
    return _full(r)
