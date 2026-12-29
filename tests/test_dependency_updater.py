"""
tests/test_dependency_updater.py
--------------------------------
Unit tests for AST-based target-repo requirements.txt diffing and updates.
"""

from code_migration_swarm.dependency_updater import (
    check_dependency_conflicts,
    compute_dependency_changes,
    format_dependency_report,
)


def test_dependency_diff_requests_to_httpx_and_pydantic():
    completed = [
        {
            "file_path": "models.py",
            "legacy_code": "import time\nclass Item: pass\n",
            "migrated_code": "import asyncio\nfrom pydantic import BaseModel\nclass Item(BaseModel): pass\n",
        },
        {
            "file_path": "client.py",
            "legacy_code": "import requests\nfrom models import Item\n",
            "migrated_code": "import httpx\nimport yaml\nfrom models import Item\n",
        },
    ]
    existing_reqs = "requests==2.31.0\nflask==3.0.0\n"

    changes = compute_dependency_changes(completed, existing_requirements_text=existing_reqs)

    assert changes["added"] == ["httpx", "pydantic", "PyYAML"]
    assert changes["removed"] == ["requests"]
    assert changes["retained"] == []

    updated = changes["updated_requirements"]
    assert "# REMOVED_BY_MIGRATION: requests==2.31.0" in updated
    assert "flask==3.0.0" in updated
    assert "httpx" in updated
    assert "PyYAML" in updated
    assert "pydantic" in updated
    assert "asyncio" not in updated
    assert "models" not in updated

    report = format_dependency_report(changes)
    assert "### Dependency Changes" in report
    assert "`httpx`" in report
    assert "`requests`" in report


def test_dependency_diff_stdlib_only():
    completed = [
        {
            "file_path": "service.py",
            "legacy_code": "import time\nimport sqlite3\n",
            "migrated_code": "import asyncio\nimport sqlite3\nfrom dataclasses import dataclass\n",
        }
    ]
    changes = compute_dependency_changes(completed)
    assert changes["added"] == []
    assert changes["removed"] == []
    assert changes["retained"] == []
    assert "stdlib only" in format_dependency_report(changes)


def test_dependency_conflict_check_empty_and_report(monkeypatch):
    assert check_dependency_conflicts("")["ok"] is True

    import subprocess
    class FakeProc:
        returncode = 1
        stdout = ""
        stderr = "No solution found: pkg-a>=2.0 conflicts with pkg-b==1.0"

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: FakeProc())
    res = check_dependency_conflicts("pkg-a>=2.0\npkg-b==1.0\n")
    assert res["ok"] is False
    assert "conflicts with" in res["conflicts"]

    report = format_dependency_report({"added": [], "removed": [], "retained": [], "conflict_check": res})
    assert "CONFLICT DETECTED" in report
