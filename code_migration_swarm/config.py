"""
config.py
---------
Single typed configuration object for SwarmGraphBuilder, replacing
scattered constructor flags.
"""

from dataclasses import dataclass
from typing import Optional

from .env_manager import ManagedEnv
from .upgrade_rules import UpgradeProfile


@dataclass
class SwarmConfig:
    timeout_seconds: int = 25
    upgrade_profile: Optional[UpgradeProfile] = None
    check_dep_conflicts: bool = False
    checkpoint_path: Optional[str] = None
    resume: bool = False
    max_file_failures_before_reset: int = 2
    skip_architect: bool = False
    use_repo_tests: bool = False
    target_env: Optional[ManagedEnv] = None
    test_cmd: Optional[str] = None
    chunk_threshold_lines: int = 600
    deterministic_first: bool = False

