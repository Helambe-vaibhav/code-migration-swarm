"""
sandbox.py
----------
Isolated code execution sandbox.
Compiles migrated modules and executes synthesized pytest test suites,
capturing stdout, stderr, exit codes, and actionable stack traces for self-healing loops.
"""

import os
import shlex
import sys
import shutil
import tempfile
import subprocess
import py_compile
import re
from pathlib import Path
from typing import Dict, List, Optional

from .state import SandboxExecutionResult


class ExecutionSandbox:
    """
    Manages runtime evaluation of modernized code and tests.
    Supports hardened Docker container isolation (`mode="docker"` or `"auto"` when
    Docker is available) with explicit fallback reporting (`sandbox_backend`).
    """

    SECRET_ENV_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH")

    def __init__(
        self,
        timeout_seconds: int = 20,
        mode: str = "auto",
        docker_image: str = "python:3.12-slim",
        memory_limit: str = "256m",
        cpus: str = "1",
        pids_limit: int = 64,
        python_bin: Optional[str] = None,
        test_cmd: Optional[str] = None,
    ):
        self.timeout_seconds = timeout_seconds
        self.mode = mode
        self.docker_image = docker_image
        self.memory_limit = memory_limit
        self.cpus = cpus
        self.pids_limit = pids_limit
        self.python_bin = python_bin
        self.test_cmd = test_cmd

    @classmethod
    def _sanitized_env(cls, temp_path: Path) -> Dict[str, str]:
        """Strip obvious secret/credential environment variables before running subprocess code."""
        cleaned = {}
        for k, v in os.environ.items():
            upper = k.upper()
            if any(marker in upper for marker in cls.SECRET_ENV_MARKERS) or upper.startswith(("AWS_", "OPENAI_", "ANTHROPIC_", "GEMINI_")):
                continue
            cleaned[k] = v
        cleaned["PYTHONPATH"] = str(temp_path) + os.pathsep + cleaned.get("PYTHONPATH", "")
        return cleaned

    @staticmethod
    def is_docker_available() -> bool:
        docker_bin = shutil.which("docker")
        if not docker_bin:
            return False
        try:
            proc = subprocess.run(
                [docker_bin, "info"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
            return proc.returncode == 0
        except Exception:
            return False

    def _resolve_backend(self) -> str:
        if self.mode == "subprocess":
            return "subprocess"
        if self.mode == "docker":
            if not self.is_docker_available():
                raise RuntimeError("Docker sandbox mode requested, but Docker daemon is unavailable.")
            return "docker"
        # "auto": prefer Docker when reachable, else report subprocess explicitly
        return "docker" if self.is_docker_available() else "subprocess"

    def _build_docker_command(self, temp_path: Path, test_filename: str) -> List[str]:
        docker_bin = shutil.which("docker") or "docker"
        return [
            docker_bin,
            "run",
            "--rm",
            "--network=none",
            f"--memory={self.memory_limit}",
            f"--cpus={self.cpus}",
            f"--pids-limit={self.pids_limit}",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,size=64m",
            "-e",
            "PYTHONPATH=/workspace",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-w",
            "/workspace",
            "-v",
            f"{temp_path.resolve()}:/workspace:ro",
            self.docker_image,
            "python",
            "-m",
            "pytest",
            "-v",
            "--tb=short",
            "-o",
            "asyncio_mode=auto",
            "-o",
            "cache_dir=/tmp/.pytest_cache",
            f"/workspace/{test_filename}",
        ]

    def evaluate_code_and_tests(
        self,
        migrated_code: str,
        module_name: str,
        test_code: str,
        dependency_files: Optional[Dict[str, str]] = None
    ) -> SandboxExecutionResult:
        """
        Executes test suite against migrated code in an isolated Docker container
        (when available) or temporary subprocess directory.
        """
        backend = self._resolve_backend()

        with tempfile.TemporaryDirectory(prefix="swarm_sandbox_") as temp_dir:
            temp_path = Path(temp_dir)

            def _ensure_package_inits(target_file: Path):
                parent = target_file.parent
                while parent != temp_path and parent != parent.parent:
                    init_file = parent / "__init__.py"
                    if not init_file.exists():
                        init_file.write_text("", encoding="utf-8")
                    parent = parent.parent

            # Write dependency files if any
            if dependency_files:
                for dep_name, dep_content in dependency_files.items():
                    target_file = temp_path / dep_name
                    target_file.parent.mkdir(parents=True, exist_ok=True)
                    _ensure_package_inits(target_file)
                    target_file.write_text(dep_content, encoding="utf-8")

            # Write target module
            module_file = temp_path / module_name
            module_file.parent.mkdir(parents=True, exist_ok=True)
            _ensure_package_inits(module_file)
            module_file.write_text(migrated_code, encoding="utf-8")

            # 1. Syntax Compilation Check
            try:
                py_compile.compile(str(module_file), doraise=True)
            except py_compile.PyCompileError as pe:
                return SandboxExecutionResult(
                    success=False,
                    exit_code=1,
                    stderr=str(pe),
                    error_summary=f"Syntax Error during compilation: {str(pe)}",
                    sandbox_backend=backend,
                )

            # Write test file
            test_filename = f"test_{Path(module_name).stem}.py"
            test_file = temp_path / test_filename
            test_file.write_text(test_code, encoding="utf-8")

            # 2. Syntax Check Test File
            try:
                py_compile.compile(str(test_file), doraise=True)
            except py_compile.PyCompileError as pe:
                return SandboxExecutionResult(
                    success=False,
                    exit_code=1,
                    stderr=str(pe),
                    error_summary=f"Synthesized test compilation error: {str(pe)}",
                    sandbox_backend=backend,
                )

            # 3. Execute Pytest (or real repo test_cmd) inside Docker or isolated temp subprocess
            if backend == "docker":
                cmd = self._build_docker_command(temp_path, test_filename)
                env = self._sanitized_env(temp_path)
                cwd = None
            else:
                env = self._sanitized_env(temp_path)
                if self.test_cmd:
                    tokens = shlex.split(self.test_cmd)
                    if tokens and tokens[0] in ("pytest", "python", "python3"):
                        py_exe = self.python_bin or sys.executable
                        cmd = [py_exe, "-m", "pytest", *tokens[1:]] if tokens[0] == "pytest" else [py_exe, *tokens[1:]]
                    else:
                        cmd = tokens
                else:
                    cmd = [
                        self.python_bin or sys.executable,
                        "-m",
                        "pytest",
                        "-v",
                        "--tb=short",
                        "-o",
                        "asyncio_mode=auto",
                        str(test_file),
                    ]
                cwd = str(temp_path)

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=cwd,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=self.timeout_seconds,
                )

                stdout = proc.stdout
                stderr = proc.stderr
                exit_code = proc.returncode

                # Parse test metrics
                passed = 0
                failed = 0
                match_passed = re.search(r"(\d+)\s+passed", stdout)
                if match_passed:
                    passed = int(match_passed.group(1))

                match_failed = re.search(r"(\d+)\s+failed", stdout)
                if match_failed:
                    failed = int(match_failed.group(1))

                error_summary = None
                if exit_code != 0:
                    error_lines = []
                    for line in (stdout + "\n" + stderr).splitlines():
                        stripped = line.strip()
                        if (
                            stripped.startswith("E ")
                            or stripped.startswith("E\t")
                            or "raise " in stripped
                            or any(
                                marker in stripped
                                for marker in (
                                    "ERROR",
                                    "FAIL",
                                    "AssertionError",
                                    "Traceback",
                                    "TypeError",
                                    "AttributeError",
                                    "ImportError",
                                    "ModuleNotFoundError",
                                    "ValueError",
                                    "KeyError",
                                    "NameError",
                                    "RuntimeError",
                                    "SyntaxError",
                                )
                            )
                        ):
                            error_lines.append(stripped)
                    error_summary = "\n".join(error_lines[-20:]) if error_lines else "Test suite failed with non-zero exit code."

                return SandboxExecutionResult(
                    success=(exit_code == 0),
                    exit_code=exit_code,
                    stdout=stdout,
                    stderr=stderr,
                    tests_total=passed + failed,
                    tests_passed=passed,
                    tests_failed=failed,
                    error_summary=error_summary,
                    sandbox_backend=backend,
                )

            except subprocess.TimeoutExpired:
                return SandboxExecutionResult(
                    success=False,
                    exit_code=124,
                    error_summary=f"Sandbox execution timed out after {self.timeout_seconds} seconds (possible infinite loop or blocking call).",
                    sandbox_backend=backend,
                )
            except Exception as ex:
                return SandboxExecutionResult(
                    success=False,
                    exit_code=-1,
                    stderr=str(ex),
                    error_summary=f"Sandbox execution system error: {str(ex)}",
                    sandbox_backend=backend,
                )
