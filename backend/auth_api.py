"""Auth for GLOF-SAFE: register / login / me. Stdlib-only (PBKDF2 + HS256 JWT)."""
import os, hmac, hashlib, base64, json, time, secrets
from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel
from sqlalchemy import Column, Integer, String, text
from sqlalchemy.orm import Session
from database import Base, engine, get_db

SECRET = os.getenv("GLOF_SECRET", "change-me-in-production").encode()
TTL = 60 * 60 * 24 * 7
GOV_CODE = os.getenv("GLOF_GOV_CODE", "GOV-2026-DEMO")          # change in production
DEMO_GOV = os.getenv("GLOF_DEMO_GOV", "1") == "1"                 # set to 0 to disable the one-click government demo

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    pw_hash = Column(String, nullable=False)
    role = Column(String, default="citizen")   # "citizen" | "government"

Base.metadata.create_all(bind=engine)
with engine.begin() as _c:   # add the role column to an existing users table (SQLite)
    if "role" not in [r[1] for r in _c.execute(text("PRAGMA table_info(users)"))]:
        _c.execute(text("ALTER TABLE users ADD COLUMN role VARCHAR DEFAULT 'citizen'"))
router = APIRouter(prefix="/auth", tags=["Auth"])

class RegisterIn(BaseModel):
    name: str
    email: str
    password: str
    role: str = "citizen"
    gov_code: str = ""

class DemoIn(BaseModel):
    role: str = "citizen"

class LoginIn(BaseModel):
    email: str
    password: str

def _b64(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def _unb64(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
def _hash(pw, salt=None):
    salt = salt or secrets.token_hex(8)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 120_000).hex()
def _check(pw, stored):
    return hmac.compare_digest(_hash(pw, stored.split("$")[0]), stored)
def _token(uid):
    body = _b64(json.dumps({"sub": uid, "exp": int(time.time()) + TTL}).encode())
    return body + "." + _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())
def _public(u): return {"id": u.id, "name": u.name, "email": u.email, "role": u.role or "citizen"}

def user_from_token(token, db):
    try:
        body, sig = (token or "").removeprefix("Bearer ").split(".")
        good = _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())
        data = json.loads(_unb64(body))
        if not hmac.compare_digest(sig, good) or data["exp"] < time.time():
            raise ValueError
        user = db.get(User, data["sub"])
        if user: return user
    except Exception:
        pass
    raise HTTPException(401, "Invalid or expired session")

def current_user(authorization: str = Header(None), db: Session = Depends(get_db)):
    return user_from_token(authorization, db)

@router.post("/register")
def register(p: RegisterIn, db: Session = Depends(get_db)):
    email = p.email.strip().lower()
    if "@" not in email or len(p.password) < 6 or not p.name.strip():
        raise HTTPException(400, "Enter a name, valid email and a password of 6+ characters")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email already exists")
    role = "government" if p.role == "government" else "citizen"
    if role == "government" and not hmac.compare_digest(p.gov_code.encode(), GOV_CODE.encode()):
        raise HTTPException(403, "Invalid government access code")
    u = User(name=p.name.strip(), email=email, pw_hash=_hash(p.password), role=role)
    db.add(u); db.commit(); db.refresh(u)
    return {"token": _token(u.id), "user": _public(u)}

@router.post("/login")
def login(p: LoginIn, db: Session = Depends(get_db)):
    u = db.query(User).filter(User.email == p.email.strip().lower()).first()
    if not u or not _check(p.password, u.pw_hash):
        raise HTTPException(401, "Incorrect email or password")
    return {"token": _token(u.id), "user": _public(u)}

@router.get("/me")
def me(user: User = Depends(current_user)):
    return _public(user)

def require_gov(user: User = Depends(current_user)):
    if (user.role or "citizen") != "government":
        raise HTTPException(403, "Government access only")
    return user

@router.post("/demo")
def demo(p: DemoIn = DemoIn(), db: Session = Depends(get_db)):
    """One-click demo session for either portal. Demo accounts get a random
    password, so they can only be entered through this endpoint."""
    role = "government" if p.role == "government" else "citizen"
    if role == "government" and not DEMO_GOV:
        raise HTTPException(403, "Government demo is disabled")
    email = f"demo-{role}@glofsafe.app"
    u = db.query(User).filter(User.email == email).first()
    if not u:
        u = User(name="Demo Officer" if role == "government" else "Demo Citizen", email=email,
                 pw_hash=_hash(secrets.token_hex(8)), role=role)
        db.add(u); db.commit(); db.refresh(u)
    return {"token": _token(u.id), "user": _public(u)}
