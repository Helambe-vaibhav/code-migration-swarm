"""
tests/test_sandbox.py
---------------------
Tests verifying execution sandbox evaluation, syntax error capture, and pytest output parsing.
"""

from pathlib import Path
from code_migration_swarm.sandbox import ExecutionSandbox


def test_sandbox_passing_test():
    sandbox = ExecutionSandbox(timeout_seconds=10)
    migrated_code = """
def add(a: int, b: int) -> int:
    return a + b
"""
    test_code = """
from target_mod import add

def test_add_success():
    assert add(2, 3) == 5
"""
    result = sandbox.evaluate_code_and_tests(
        migrated_code=migrated_code,
        module_name="target_mod.py",
        test_code=test_code
    )

    assert result.success is True
    assert result.exit_code == 0
    assert result.tests_passed == 1


def test_sandbox_syntax_error():
    sandbox = ExecutionSandbox(timeout_seconds=10)
    invalid_code = "def broken_syntax( {:"
    test_code = "def test_noop(): pass"

    result = sandbox.evaluate_code_and_tests(
        migrated_code=invalid_code,
        module_name="invalid.py",
        test_code=test_code
    )

    assert result.success is False
    assert result.error_summary is not None
    assert "Syntax Error" in result.error_summary


def test_sandbox_failing_assertion():
    sandbox = ExecutionSandbox(timeout_seconds=10)
    code = "def compute(): return 42"
    failing_test = """
from testee import compute
def test_fails():
    assert compute() == 999
"""
    result = sandbox.evaluate_code_and_tests(
        migrated_code=code,
        module_name="testee.py",
        test_code=failing_test
    )

    assert result.success is False
    assert result.exit_code != 0
    assert result.tests_failed == 1


def test_sandbox_docker_command_hardening(tmp_path: Path):
    sandbox = ExecutionSandbox(timeout_seconds=15, mode="auto", docker_image="python:3.12-slim")
    cmd = sandbox._build_docker_command(tmp_path, "test_mod.py")

    assert "run" in cmd
    assert "--rm" in cmd
    assert "--network=none" in cmd
    assert "--read-only" in cmd
    assert "--memory=256m" in cmd
    assert "--pids-limit=64" in cmd
    assert any(arg.endswith(":/workspace:ro") for arg in cmd)


def test_sandbox_reports_backend_and_requires_docker_when_forced(monkeypatch):
    monkeypatch.setattr(ExecutionSandbox, "is_docker_available", staticmethod(lambda: False))

    auto_sb = ExecutionSandbox(timeout_seconds=10, mode="auto")
    res = auto_sb.evaluate_code_and_tests("def ok(): return 1", "ok.py", "from ok import ok\ndef test_ok(): assert ok() == 1")
    assert res.success is True
    assert res.sandbox_backend == "subprocess"

    strict_sb = ExecutionSandbox(timeout_seconds=10, mode="docker")
    try:
        strict_sb.evaluate_code_and_tests("def ok(): return 1", "ok.py", "def test_ok(): pass")
        assert False, "Expected RuntimeError when Docker is unavailable in docker mode"
    except RuntimeError as exc:
        assert "Docker daemon is unavailable" in str(exc)


def test_sandbox_preserves_custom_exception_line_in_error_summary():
    sandbox = ExecutionSandbox(timeout_seconds=10, mode="subprocess")
    code = "class EmptyExpressionError(Exception): pass\ndef parse(x):\n    raise EmptyExpressionError('cannot be empty')"
    test_code = "from mod_exc import parse\ndef test_err():\n    parse('')"
    res = sandbox.evaluate_code_and_tests(code, "mod_exc.py", test_code)
    assert res.success is False
    assert res.error_summary is not None
    assert "EmptyExpressionError" in res.error_summary
    assert "cannot be empty" in res.error_summary


def test_sandbox_strips_secret_env_vars(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value")
    monkeypatch.setenv("MY_SERVICE_TOKEN", "tok-123")
    monkeypatch.setenv("SAFE_FLAG", "yes")
    env = ExecutionSandbox._sanitized_env(tmp_path)
    assert "OPENAI_API_KEY" not in env
    assert "MY_SERVICE_TOKEN" not in env
    assert env.get("SAFE_FLAG") == "yes"
    assert str(tmp_path) in env["PYTHONPATH"]


def test_sandbox_runs_custom_test_cmd():
    sandbox = ExecutionSandbox(timeout_seconds=10, mode="subprocess", test_cmd="python -c 'from target_x import val; assert val == 7'")
    res = sandbox.evaluate_code_and_tests("val = 7\n", "target_x.py", "def test_unused(): pass\n")
    assert res.success is True
    assert res.exit_code == 0
