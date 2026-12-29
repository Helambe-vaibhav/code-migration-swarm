"""
checkpoint_store.py
-------------------
Persistent JSON checkpointing for stop-and-resume migrations.
Saves completed and failed modules to disk after every step so token-limit
stops or crashes never force re-running already-completed files.
Tracks per-file failure counts and triggers a clean reset from legacy source
after repeated failures.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_CHECKPOINT_FILENAME = ".migration_checkpoint.json"


class MigrationCheckpointStore:
    def __init__(self, checkpoint_path: Path):
        self.path = Path(checkpoint_path)
        self.data: Dict[str, Any] = {
            "updated_at": datetime.now().isoformat(),
            "files": {},
        }
        if self.path.exists():
            self.load()

    def load(self) -> None:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "files" in raw:
            self.data = raw

    def save(self) -> None:
        self.data["updated_at"] = datetime.now().isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def get_file_record(self, file_path: str) -> Optional[Dict[str, Any]]:
        return self.data["files"].get(file_path)

    def mark_completed(self, record: Dict[str, Any]) -> None:
        fp = record["file_path"]
        prev = self.data["files"].get(fp, {})
        self.data["files"][fp] = {
            **record,
            "status": "completed",
            "failure_count": prev.get("failure_count", 0),
            "last_error": None,
        }
        self.save()

    def mark_failed(self, file_path: str, error: str) -> int:
        prev = self.data["files"].get(file_path, {})
        new_count = int(prev.get("failure_count", 0)) + 1
        self.data["files"][file_path] = {
            "file_path": file_path,
            "status": "failed",
            "failure_count": new_count,
            "last_error": error,
        }
        self.save()
        return new_count

    def should_force_legacy_reset(self, file_path: str, max_failures: int = 2) -> bool:
        rec = self.data["files"].get(file_path)
        if not rec:
            return False
        return rec.get("status") == "failed" and int(rec.get("failure_count", 0)) >= max_failures

    def get_completed_records(self) -> List[Dict[str, Any]]:
        return [
            {k: v for k, v in rec.items() if k not in ("status", "failure_count", "last_error")}
            for rec in self.data["files"].values()
            if rec.get("status") == "completed"
        ]

    def get_completed_paths(self) -> set:
        return {fp for fp, rec in self.data["files"].items() if rec.get("status") == "completed"}

    def clear_file(self, file_path: str) -> None:
        if file_path in self.data["files"]:
            del self.data["files"][file_path]
            self.save()

