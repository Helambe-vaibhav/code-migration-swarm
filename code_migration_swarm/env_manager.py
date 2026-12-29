"""
env_manager.py
--------------
Dual Isolated Environment Manager for code-migration-swarm.
Creates and manages separate `legacy` and `target` virtual environments
(completely isolated from the swarm orchestrator's own .venv) using `uv`
(preferred) or stdlib `venv` + `pip`, eliminating version/package leakage
between the orchestrator, legacy codebase, and modernized target codebase.
"""

import ast
import json
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import distributions
from pathlib import Path
from typing import Dict, List, Optional


class ManagedEnv:
    """Represents a single isolated Python virtual environment."""

    def __init__(self, name: str, path: Path, python_version: Optional[str] = None):
        self.name = name
        self.path = path
        self.python_version = python_version

    @property
    def python_bin(self) -> Path:
        win_py = self.path / "Scripts" / "python.exe"
        if win_py.exists():
            return win_py
        return self.path / "bin" / "python"

    def create(self) -> "ManagedEnv":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        uv_bin = shutil.which("uv")
        if uv_bin:
            cmd = [uv_bin, "venv", "--quiet", str(self.path)]
            if self.python_version:
                cmd.extend(["--python", self.python_version])
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"Failed to create '{self.name}' venv via uv: {proc.stderr or proc.stdout}")
        else:
            cmd = [sys.executable, "-m", "venv", str(self.path)]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"Failed to create '{self.name}' venv: {proc.stderr or proc.stdout}")
        return self

    def install_packages(self, packages: List[str], timeout: int = 180) -> Dict:
        if not packages:
            return {"ok": True, "installed": [], "error": None}
        uv_bin = shutil.which("uv")
        if uv_bin:
            cmd = [uv_bin, "pip", "install", "--quiet", "--python", str(self.python_bin), *packages]
        else:
            cmd = [str(self.python_bin), "-m", "pip", "install", "--quiet", *packages]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "installed": packages if proc.returncode == 0 else [],
            "error": None if proc.returncode == 0 else (proc.stderr or proc.stdout).strip(),
        }

    def install_requirements(self, requirements_path: Path, timeout: int = 240) -> Dict:
        if not requirements_path.exists():
            return {"ok": True, "requirements": None, "error": None}
        uv_bin = shutil.which("uv")
        if uv_bin:
            cmd = [uv_bin, "pip", "install", "--quiet", "--python", str(self.python_bin), "-r", str(requirements_path)]
        else:
            cmd = [str(self.python_bin), "-m", "pip", "install", "--quiet", "-r", str(requirements_path)]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "requirements": str(requirements_path),
            "error": None if proc.returncode == 0 else (proc.stderr or proc.stdout).strip(),
        }

    def get_installed_packages(self) -> List[str]:
        """Inspect installed packages strictly inside THIS venv (never the orchestrator's)."""
        script = (
            "import importlib.metadata, json; "
            "print(json.dumps(sorted({(d.metadata.get('Name') or '').strip().lower() "
            "for d in importlib.metadata.distributions() if d.metadata.get('Name')})))"
        )
        proc = subprocess.run(
            [str(self.python_bin), "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            return []
        return json.loads(proc.stdout.strip() or "[]")

    def get_python_version_info(self) -> str:
        proc = subprocess.run(
            [str(self.python_bin), "-c", "import platform; print(platform.python_version())"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )
        return proc.stdout.strip() if proc.returncode == 0 else "unknown"

    def run_python(self, args: List[str], cwd: Optional[Path] = None, pythonpath: Optional[str] = None, timeout: int = 60) -> subprocess.CompletedProcess:
        import os
        env = os.environ.copy()
        if pythonpath is not None:
            env["PYTHONPATH"] = pythonpath
        return subprocess.run(
            [str(self.python_bin), *args],
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )

    def remove(self) -> None:
        if self.path.exists():
            shutil.rmtree(self.path, ignore_errors=True)


class DualEnvironmentManager:
    """
    Creates and manages paired isolated `legacy` and `target` virtual environments
    under a workspace directory (or temporary directory if none is provided).
    """

    def __init__(
        self,
        base_dir: Optional[Path] = None,
        legacy_python: Optional[str] = None,
        target_python: Optional[str] = None,
    ):
        self._owns_temp = base_dir is None
        self.base_dir = Path(base_dir) if base_dir else Path(tempfile.mkdtemp(prefix="swarm_dual_env_"))
        self.legacy_env = ManagedEnv("legacy", self.base_dir / "legacy_venv", python_version=legacy_python)
        self.target_env = ManagedEnv("target", self.base_dir / "target_venv", python_version=target_python)

    def setup(
        self,
        legacy_requirements: Optional[Path] = None,
        target_requirements: Optional[Path] = None,
        install_test_runner: bool = True,
    ) -> Dict:
        self.legacy_env.create()
        self.target_env.create()

        report: Dict = {
            "legacy_python": self.legacy_env.get_python_version_info(),
            "target_python": self.target_env.get_python_version_info(),
            "legacy_install": None,
            "target_install": None,
        }

        if install_test_runner:
            self.legacy_env.install_packages(["pytest", "pytest-asyncio"])
            self.target_env.install_packages(["pytest", "pytest-asyncio"])

        if legacy_requirements and Path(legacy_requirements).exists():
            report["legacy_install"] = self.legacy_env.install_requirements(Path(legacy_requirements))
        if target_requirements and Path(target_requirements).exists():
            report["target_install"] = self.target_env.install_requirements(Path(target_requirements))

        return report

    def cleanup(self) -> None:
        if self._owns_temp and self.base_dir.exists():
            shutil.rmtree(self.base_dir, ignore_errors=True)
        else:
            self.legacy_env.remove()
            self.target_env.remove()

    def __enter__(self) -> "DualEnvironmentManager":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.cleanup()


COMMON_TARGET_PACKAGES = {
    "pydantic", "httpx", "sqlalchemy", "fastapi",
    "aiofiles", "aiosqlite", "asyncpg", "aiohttp", "pytest",
}


def discover_installed_packages() -> List[str]:
    """Dynamically lists installed packages in the active Python environment."""
    names = set()
    for dist in distributions():
        name = (dist.metadata.get("Name") or "").strip().lower()
        if name:
            names.add(name)
    return sorted(names)


def filter_relevant_packages(source_code: str, installed_packages: List[str]) -> List[str]:
    """Trim installed package list to only imports used by this file + common async targets."""
    imported = set()
    try:
        tree = ast.parse(source_code)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0].lower().replace("_", "-"))
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0].lower().replace("_", "-"))
    except SyntaxError:
        pass
    keep = imported | COMMON_TARGET_PACKAGES
    return [pkg for pkg in installed_packages if pkg.replace("_", "-") in keep]
