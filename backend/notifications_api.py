"""Alert Center API (sending, scanning and the recipient list are government-only; citizens can subscribe themselves): broadcast alerts to recipients, auto-scan lakes, keep a history log.
Uses the existing alert_service / notification_service / recipient_service modules.
SMS delivery is still the prototype 'NOTIFICATION_QUEUED' sender (no real SMS provider)."""
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.orm import Session

from database import Base, engine, get_db
from models import GlacialLake
from auth_api import current_user, require_gov
from alert_service import create_alert
from notification_service import send_notification
from recipient_service import get_recipients, add_recipient, remove_recipient
from risk_summary_api import get_risk_summary

LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW")


class NotificationLog(Base):
    __tablename__ = "notification_log"
    id = Column(Integer, primary_key=True, index=True)
    lake_name = Column(String, nullable=False)
    risk_level = Column(String, nullable=False)
    priority = Column(String, default="ADVISORY")
    message = Column(String, default="")
    recipients = Column(Integer, default=0)
    source = Column(String, default="MANUAL")
    timestamp = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)
router = APIRouter(prefix="/notifications", tags=["Notifications"])


class SendIn(BaseModel):
    lake_id: int
    risk_level: str = "HIGH"


class RecipientIn(BaseModel):
    name: str
    phone: str
    role: str = "PUBLIC"


def _row(r):
    return {"id": r.id, "lake_name": r.lake_name, "risk_level": r.risk_level, "priority": r.priority,
            "message": r.message, "recipients": r.recipients, "source": r.source,
            "timestamp": r.timestamp.isoformat() + "Z"}


def _dispatch(db, lake_name, risk, source):
    alert = create_alert(risk_level=risk, lake_name=lake_name)
    active = [r for r in get_recipients() if r.get("active", True)]
    sent = [send_notification(r, alert["message"], alert["risk_level"]) for r in active]
    row = NotificationLog(lake_name=lake_name, risk_level=alert["risk_level"], priority=alert["priority"],
                          message=alert["message"], recipients=len(sent), source=source)
    db.add(row); db.commit(); db.refresh(row)
    return {"alert": _row(row), "notifications": sent}


@router.get("/log")
def log(limit: int = 50, db: Session = Depends(get_db)):
    rows = db.query(NotificationLog).order_by(NotificationLog.id.desc()).limit(limit).all()
    return [_row(r) for r in rows]


@router.get("/recipients")
def recipients(user=Depends(require_gov)):
    return get_recipients()


@router.post("/recipients")
def new_recipient(p: RecipientIn, user=Depends(current_user)):
    if not p.name.strip() or len(p.phone.strip()) < 6:
        raise HTTPException(400, "Enter a name and a valid phone number")
    return add_recipient(p.name.strip(), p.phone.strip(), p.role.upper())

@router.delete("/recipients/{recipient_id}")
def delete_recipient(recipient_id: str, user=Depends(require_gov)):
    removed = remove_recipient(recipient_id)
    if not removed:
        raise HTTPException(404, "Recipient not found")
    return {"deleted": True, "recipient_id": recipient_id}

@router.post("/send")
def send(p: SendIn, db: Session = Depends(get_db), user=Depends(require_gov)):
    risk = p.risk_level.upper()
    if risk not in LEVELS:
        raise HTTPException(400, "risk_level must be one of " + ", ".join(LEVELS))
    lake = db.query(GlacialLake).filter(GlacialLake.id == p.lake_id).first()
    if not lake:
        raise HTTPException(404, "Lake not found")
    return _dispatch(db, lake.name, risk, "MANUAL")


@router.post("/auto-scan")
def auto_scan(db: Session = Depends(get_db), user=Depends(require_gov)):
    """Scan every lake (simulated monitoring) and alert for HIGH/CRITICAL ones.
    Skips a lake if the same alert was already sent in the last 10 minutes; max 8 per scan."""
    summary = get_risk_summary()
    cutoff = datetime.utcnow() - timedelta(minutes=10)
    risky = sorted((l for l in summary["lakes"] if l["risk_level"] in ("HIGH", "CRITICAL")),
                   key=lambda l: -l["risk_score"])[:8]
    fired = []
    for l in risky:
        dup = db.query(NotificationLog).filter(NotificationLog.lake_name == l["name"],
              NotificationLog.risk_level == l["risk_level"], NotificationLog.timestamp > cutoff).first()
        if not dup:
            fired.append(_dispatch(db, l["name"], l["risk_level"], "AUTO_SCAN")["alert"])
    return {"lakes_scanned": summary["total_lakes"], "risky_lakes": len(risky), "alerts_sent": len(fired), "alerts": fired}
