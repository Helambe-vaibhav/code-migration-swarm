# Legacy report utils (duplicate filename `utils.py` across packages!)


def compute_stats(records):
    values = [r["value"] for r in records]
    if not values:
        return {"count": 0, "total": 0.0, "average": 0.0, "max": 0.0}
    total = round(sum(values), 2)
    return {
        "count": len(values),
        "total": total,
        "average": round(total / len(values), 2),
        "max": max(values),
    }


def format_summary_line(label, total):
    return "%s: %.2f" % (label, total)

