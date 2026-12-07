"""Heuristic authenticity checks for citizen incident photos.

Looks at: camera timestamp (EXIF) vs now, GPS in the photo vs the reported place and the
nearest monitored lake, camera make/model, editing / AI-generator tags, duplicate or
re-used images, resolution and how well the text matches a known hazard.

IMPORTANT: this CANNOT prove a photo is real. EXIF can be faked and messaging apps strip it.
It produces a trust score to help an officer prioritise - a human makes the final call."""
import hashlib, io, math
from datetime import datetime, timezone
from PIL import Image

EDIT_MARKERS = ("photoshop", "gimp", "canva", "snapseed", "lightroom", "picsart", "pixlr",
                "faceapp", "stable diffusion", "midjourney", "dall-e", "dall·e", "firefly", "leonardo")


def haversine(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def _dms(v, ref):
    d = float(v[0]) + float(v[1]) / 60 + float(v[2]) / 3600
    return -d if str(ref) in ("S", "W") else d


def read_meta(img, raw):
    ex = img.getexif()
    meta = {"make": str(ex.get(271) or "").strip(), "model": str(ex.get(272) or "").strip(),
            "software": str(ex.get(305) or "").strip(), "taken": None, "gps": None, "marker": None}
    try:
        sub = ex.get_ifd(0x8769)
    except Exception:
        sub = {}
    stamp = sub.get(36867) or sub.get(36868) or ex.get(306)
    if stamp:
        try:
            meta["taken"] = datetime.strptime(str(stamp).strip()[:19], "%Y:%m:%d %H:%M:%S")
        except ValueError:
            pass
    try:
        g = ex.get_ifd(0x8825)
        if g.get(2) and g.get(4):
            meta["gps"] = (_dms(g[2], g.get(1)), _dms(g[4], g.get(3)))
    except Exception:
        pass
    blob = (meta["software"] + " " + raw[:200_000].decode("latin-1").lower()).lower()
    meta["marker"] = next((m for m in EDIT_MARKERS if m in blob), None)
    return meta


def ahash(img):
    px = list(img.convert("L").resize((8, 8), Image.LANCZOS).getdata())
    avg = sum(px) / 64
    return f"{int(''.join('1' if p > avg else '0' for p in px), 2):016x}"


def hamming(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def verify_photo(data, client_taken_at, lat, lon, lakes, known, tags, now=None):
    """lakes: [(id, name, lat, lon, risk)]  known: [(incident_id, sha256, phash)]  tags: hazard tags found in text."""
    now = now or datetime.now()
    img = Image.open(io.BytesIO(data))
    meta, (w, h) = read_meta(img, data), img.size
    sha, ph = hashlib.sha256(data).hexdigest(), ahash(img)
    checks, score, caps = [], 20, []   # caps: a serious failure limits the best possible score

    def add(name, status, pts, detail, tip="", cap=None):
        nonlocal score
        score += pts
        if cap is not None:
            caps.append(cap)
        checks.append({"name": name, "status": status, "points": pts, "detail": detail, "tip": tip if status != "pass" else ""})

    # 1. When was it taken?
    if meta["taken"]:
        age = (now - meta["taken"]).total_seconds() / 3600
        if age < -14:
            add("Photo date", "fail", -15, f"Camera date is in the future ({meta['taken']:%d %b %Y %H:%M}).", "Check your phone's date and time.", 55)
        elif age <= 3:
            add("Photo date", "pass", 30, f"Taken {max(age, 0) * 60:.0f} min ago ({meta['taken']:%d %b %H:%M}).")
        elif age <= 24:
            add("Photo date", "pass", 20, f"Taken {age:.0f} h ago ({meta['taken']:%d %b %H:%M}).")
        elif age <= 72:
            add("Photo date", "warn", 5, f"Taken {age / 24:.1f} days ago.", "Upload photos taken today.")
        else:
            add("Photo date", "fail", -10, f"Taken {age / 24:.0f} days ago - may be an old photo.", "Upload a photo taken at the time of the incident.", 55)
    else:
        try:
            c = datetime.fromisoformat(client_taken_at.replace("Z", "+00:00"))
            c_age = (datetime.now(timezone.utc) - c).total_seconds() / 3600 if c.tzinfo else None
        except Exception:
            c_age = None
        if c_age is not None and 0 <= c_age <= 24:
            add("Photo date", "warn", 8, "No camera timestamp in the file (screenshots and chat apps remove it); the file itself is recent.", "Send the original photo from your camera.")
        else:
            add("Photo date", "warn", -5, "No camera timestamp and no recent file date - cannot confirm when it was taken.", "Send the original photo from your camera.")

    # 2. Camera + editing
    cam = f"{meta['make']} {meta['model']}".strip()
    add("Camera", "pass" if cam else "warn", 8 if cam else 0, f"Taken with {cam}." if cam else "No camera make/model in the file.", "Use your phone camera directly.")
    if meta["marker"]:
        add("Editing / AI tags", "fail", -25, f"File carries a '{meta['marker']}' marker (edited or AI-generated).", "Do not edit or filter the photo.", 35)
    else:
        add("Editing / AI tags", "pass", 0, "No editing or AI-generator markers found.")

    # 3. Where? photo GPS vs reported place vs nearest lake
    ref = (lat, lon)
    if meta["gps"]:
        d = haversine(lat, lon, *meta["gps"])
        if d <= 2:
            add("Photo GPS", "pass", 20, f"Photo GPS is {d:.1f} km from the reported place.")
        elif d <= 25:
            add("Photo GPS", "warn", 8, f"Photo GPS is {d:.0f} km from the reported place.", "Report from the place where you took the photo.")
        else:
            add("Photo GPS", "fail", -15, f"Photo GPS is {d:.0f} km away from the reported place.", "Report from the place where you took the photo.", 55)
        ref = meta["gps"]
    else:
        add("Photo GPS", "warn", 0, "No GPS data in the photo (location off, or stripped).", "Turn on location for your camera app.")
    near = None
    if lakes:
        near = min(lakes, key=lambda l: haversine(ref[0], ref[1], l[2], l[3]))
        dl = haversine(ref[0], ref[1], near[2], near[3])
        strong = bool(meta["gps"])
        if dl <= 30:
            add("Near a monitored lake", "pass", 15 if strong else 8, f"{dl:.1f} km from {near[1]}" + ("" if strong else " (based on the typed location only)."))
        elif dl <= 100:
            add("Near a monitored lake", "warn", 4, f"{dl:.0f} km from the nearest lake ({near[1]}).")
        else:
            add("Near a monitored lake", "fail", -15, f"{dl:.0f} km from the nearest monitored lake.", "", 55)
        risk = str(near[4] or "").upper()
        add("Lake risk context", "pass" if risk in ("HIGH", "CRITICAL") else "warn", 10 if risk in ("HIGH", "CRITICAL") else 0,
            f"{near[1]} is currently rated {risk.title() or 'unknown'}.")

    # 4. Re-used image?
    dup = next((k for k in known if k[1] == sha), None)
    near_dup = next((k for k in known if k[2] and hamming(k[2], ph) <= 6), None)
    if dup:
        add("Duplicate image", "fail", -40, f"Exactly the same file was already submitted in report #{dup[0]}.", "Upload only photos you took yourself.", 30)
    elif near_dup:
        add("Duplicate image", "fail", -30, f"Visually almost identical to the photo in report #{near_dup[0]}.", "Upload only photos you took yourself.", 30)
    else:
        add("Duplicate image", "pass", 5, "No earlier report uses this image.")

    # 5. Quality + text
    if min(w, h) < 400:
        add("Resolution", "warn", -5, f"Very small image ({w}x{h}).", "Send the full-size photo.")
    add("Description", "pass" if tags else "warn", 7 if tags else 0,
        ("Text mentions: " + ", ".join(tags)) if tags else "The text does not describe a recognised hazard.", "Describe what you see (water, cracks, noise...).")

    score = max(0, min(100, score, *caps))
    verdict = "LIKELY_GENUINE" if score >= 70 else "NEEDS_REVIEW" if score >= 40 else "SUSPICIOUS"
    return {"score": score, "verdict": verdict, "checks": checks, "sha256": sha, "phash": ph,
            "taken_at": meta["taken"].isoformat() if meta["taken"] else "",
            "lake": {"id": near[0], "name": near[1], "distance_km": round(haversine(ref[0], ref[1], near[2], near[3]), 1)} if near else None}
