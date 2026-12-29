# Legacy ingest utils (duplicate filename `utils.py` across packages!)
import time


def clean_value(raw):
    time.sleep(0.01)
    try:
        return round(float(raw), 2)
    except:
        return None


def normalize_records(rows, drop_invalid=True):
    cleaned = []
    for row in rows:
        val = clean_value(row.get("value"))
        if val is None and drop_invalid:
            continue
        cleaned.append({
            "source": str(row.get("source", "unknown")).strip().lower(),
            "value": 0.0 if val is None else val,
        })
    return cleaned

