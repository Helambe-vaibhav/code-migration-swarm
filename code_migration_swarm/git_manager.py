"""
git_manager.py
--------------
Safe Git versioning helper for code-migration-swarm.
Creates a dedicated branch (never modifying the original branch in place),
writes migrated files (+ optional updated requirements.txt), commits them,
and optionally tags the new migrated version.
"""

import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


def _run_git(args: List[str], cwd: Path) -> subprocess.CompletedProcess:
    git_bin = shutil.which("git") or "git"
    proc = subprocess.run(
        [git_bin, *args],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return proc


def save_migration_to_git(
    repo_root: Path,
    completed_files: List[Dict[str, Any]],
    source_subdir: str = "",
    branch_name: Optional[str] = None,
    commit_message: Optional[str] = None,
    tag_name: Optional[str] = None,
    updated_requirements: Optional[str] = None,
    pr_summary: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Writes migrated code to a new git branch, commits it, and optionally creates a tag.
    Returns metadata including branch, commit SHA, tag, and changed files.
    """
    repo_root = Path(repo_root).resolve()
    check = _run_git(["rev-parse", "--is-inside-work-tree"], repo_root)
    if check.returncode != 0:
        raise RuntimeError(f"Not a git repository: {repo_root}")

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    orig_branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root).stdout.strip()
    target_branch = branch_name or f"migration/swarm-{ts}"

    # Create and switch to new branch
    br = _run_git(["checkout", "-b", target_branch], repo_root)
    if br.returncode != 0:
        raise RuntimeError(f"Failed to create branch '{target_branch}': {br.stderr.strip()}")

    write_base = repo_root / source_subdir if source_subdir else repo_root
    written_files: List[str] = []

    for item in completed_files:
        rel_fp = item["file_path"]
        target = write_base / rel_fp
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item["migrated_code"], encoding="utf-8")
        written_files.append(str(target.relative_to(repo_root)))

    if updated_requirements and updated_requirements.strip():
        req_file = repo_root / "requirements.txt"
        req_file.write_text(updated_requirements, encoding="utf-8")
        written_files.append("requirements.txt")

    if pr_summary:
        summary_file = repo_root / "MIGRATION_SUMMARY.md"
        summary_file.write_text(pr_summary, encoding="utf-8")
        written_files.append("MIGRATION_SUMMARY.md")

    _run_git(["add", *written_files], repo_root)

    msg = commit_message or f"feat(migration): save {len(completed_files)} migrated module(s) [{ts}]"
    commit = _run_git(
        [
            "-c", "user.name=code-migration-swarm",
            "-c", "user.email=swarm@local",
            "commit", "-m", msg,
        ],
        repo_root,
    )
    if commit.returncode != 0:
        raise RuntimeError(f"Git commit failed: {commit.stderr.strip() or commit.stdout.strip()}")

    commit_sha = _run_git(["rev-parse", "--short", "HEAD"], repo_root).stdout.strip()

    created_tag = None
    if tag_name:
        t = _run_git(
            [
                "-c", "user.name=code-migration-swarm",
                "-c", "user.email=swarm@local",
                "tag", "-a", tag_name, "-m", msg,
            ],
            repo_root,
        )
        if t.returncode == 0:
            created_tag = tag_name

    diff_stat = _run_git(["diff", "--stat", f"{orig_branch}...{target_branch}"], repo_root).stdout.strip()
    return {
        "original_branch": orig_branch,
        "branch": target_branch,
        "commit_sha": commit_sha,
        "tag": created_tag,
        "files_written": written_files,
        "diff_stat": diff_stat,
    }

