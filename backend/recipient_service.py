import json
from pathlib import Path

RECIPIENT_FILE = Path(__file__).resolve().parent / "recipients.json"

def get_recipients():
    if not RECIPIENT_FILE.exists():
        return []
    try:
        return json.loads(RECIPIENT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []

def add_recipient(name, phone, role="PUBLIC"):
    recipients = get_recipients()
    next_id = max((r.get("id", 0) for r in recipients), default=0) + 1

    item = {
        "id": next_id,
        "name": name,
        "phone": phone,
        "role": role,
        "active": True
    }

    recipients.append(item)
    RECIPIENT_FILE.write_text(
        json.dumps(recipients, indent=2),
        encoding="utf-8"
    )

    return item


def remove_recipient(recipient_id):
    recipients = get_recipients()
    target = str(recipient_id).strip()
    remaining = [
        r for r in recipients
        if str(r.get("id", "")).strip() != target and str(r.get("phone", "")).strip() != target
    ]
    if len(remaining) == len(recipients):
        return False
    RECIPIENT_FILE.write_text(
        json.dumps(remaining, indent=2),
        encoding="utf-8"
    )
    return True
