# Top-level pipeline combining two packages that both define `utils.py`
from ingest.utils import normalize_records
from report.utils import compute_stats, format_summary_line


def run_pipeline(rows, label="TOTAL", drop_invalid=True):
    records = normalize_records(rows, drop_invalid=drop_invalid)
    stats = compute_stats(records)
    return {
        "records": records,
        "stats": stats,
        "summary": format_summary_line(label, stats["total"]),
    }

