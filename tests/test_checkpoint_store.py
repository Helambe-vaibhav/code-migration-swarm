"""
tests/test_checkpoint_store.py
------------------------------
Tests for persistent stop-and-resume checkpointing, skipping already-completed
files, failure counting, and forcing a clean re-migration from legacy source.
"""

from pathlib import Path
from code_migration_swarm.checkpoint_store import MigrationCheckpointStore
from code_migration_swarm.graph import SwarmGraphBuilder
from code_migration_swarm.llm_client import MockClient


def test_checkpoint_save_resume_and_force_reset(tmp_path: Path):
    ckpt_file = tmp_path / ".migration_checkpoint.json"
    store = MigrationCheckpointStore(ckpt_file)

    store.mark_completed({
        "file_path": "mod_a.py",
        "legacy_code": "def a(): return 1",
        "migrated_code": "def a() -> int: return 1",
        "synthesized_tests": "def test_a(): pass",
        "diff": "",
        "retries": 0,
        "tests_passed": 1,
    })
    assert store.mark_failed("mod_b.py", "err1") == 1
    assert store.should_force_legacy_reset("mod_b.py", max_failures=2) is False
    assert store.mark_failed("mod_b.py", "err2") == 2
    assert store.should_force_legacy_reset("mod_b.py", max_failures=2) is True

    # Reload from disk to verify persistence across process restarts
    reloaded = MigrationCheckpointStore(ckpt_file)
    assert reloaded.get_completed_paths() == {"mod_a.py"}
    assert reloaded.should_force_legacy_reset("mod_b.py", max_failures=2) is True


def test_graph_resume_skips_completed_files(tmp_path: Path):
    (tmp_path / "mod_a.py").write_text("def a(): return 1")
    (tmp_path / "mod_b.py").write_text("def b(): return 2")
    ckpt_file = tmp_path / ".migration_checkpoint.json"

    store = MigrationCheckpointStore(ckpt_file)
    store.mark_completed({
        "file_path": "mod_a.py",
        "legacy_code": "def a(): return 1",
        "migrated_code": "def a() -> int: return 1",
        "synthesized_tests": "def test_a(): pass",
        "diff": "",
        "retries": 0,
        "tests_passed": 1,
    })
    # Simulate 2 previous failures on mod_b.py -> triggers fresh legacy reset log
    store.mark_failed("mod_b.py", "fail1")
    store.mark_failed("mod_b.py", "fail2")

    builder = SwarmGraphBuilder(
        llm=MockClient(),
        checkpoint_path=str(ckpt_file),
        resume=True,
        max_file_failures_before_reset=2,
    )
    graph = builder.build(with_checkpointer=False)
    final_state = graph.invoke({
        "project_path": str(tmp_path),
        "target_stack": "python_legacy_to_async_fastapi",
        "dependency_graph": {},
        "files_to_migrate": [],
        "current_file_idx": 0,
        "current_file": "",
        "source_code": "",
        "ast_analysis": None,
        "migration_plan": None,
        "migrated_code": None,
        "synthesized_tests": None,
        "sandbox_results": None,
        "retry_count": 0,
        "max_retries": 1,
        "self_healing_feedback": None,
        "human_approval_required": False,
        "human_approved": False,
        "human_comments": None,
        "completed_files": [],
        "pr_summary": None,
        "dependency_changes": None,
        "status": "INITIALIZED",
        "logs": [],
    })

    # Only mod_b.py was scheduled to run; mod_a.py was restored from checkpoint
    assert final_state["files_to_migrate"] == ["mod_b.py"]
    assert {f["file_path"] for f in final_state["completed_files"]} == {"mod_a.py", "mod_b.py"}
    assert any("forcing fresh migration from legacy source" in l["message"] for l in final_state["logs"])

