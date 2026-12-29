"""
tests/test_env_manager.py
-------------------------
Tests for DualEnvironmentManager verifying real isolated `legacy` and `target`
virtual environments (separate from the swarm orchestrator's own .venv).
"""

import sys
from pathlib import Path
from code_migration_swarm.env_manager import DualEnvironmentManager


def test_dual_env_manager_creates_isolated_venvs(tmp_path: Path):
    with DualEnvironmentManager(base_dir=tmp_path) as mgr:
        report = mgr.setup(install_test_runner=False)

        assert mgr.legacy_env.python_bin.exists()
        assert mgr.target_env.python_bin.exists()

        # Both venvs must have distinct venv paths / sys.prefix from orchestrator's .venv
        assert mgr.legacy_env.python_bin != Path(sys.executable)
        assert mgr.target_env.python_bin != Path(sys.executable)
        assert mgr.legacy_env.path != mgr.target_env.path
        prefix_proc = mgr.target_env.run_python(["-c", "import sys; print(sys.prefix)"])
        assert Path(prefix_proc.stdout.strip()) == mgr.target_env.path

        # Version inspection works in both isolated envs
        assert report["legacy_python"] != "unknown"
        assert report["target_python"] != "unknown"

        # Empty target env must NOT leak orchestrator packages like langgraph
        target_pkgs = mgr.target_env.get_installed_packages()
        assert "langgraph" not in target_pkgs

        # Run code inside isolated env
        proc = mgr.target_env.run_python(["-c", "print('isolated_ok')"])
        assert proc.returncode == 0
        assert "isolated_ok" in proc.stdout

    # Cleaned up on context exit
    assert not mgr.legacy_env.path.exists()
    assert not mgr.target_env.path.exists()
