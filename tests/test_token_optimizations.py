"""
tests/test_token_optimizations.py
---------------------------------
Verifies all 4 token-reduction optimizations in SwarmGraphBuilder:
1. Direct-dependency AST signatures only (strips function bodies).
2. Trimmed installed-package list.
3. Optional skip_architect=True.
4. Optional use_repo_tests=True (skips LLM test synthesis).
"""

from pathlib import Path
from code_migration_swarm.graph import SwarmGraphBuilder
from code_migration_swarm.llm_client import LLMClient


class CountingMockLLM(LLMClient):
    def __init__(self):
        self.calls = []

    def invoke(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        self.calls.append((system_prompt, user_prompt))
        return "```python\ndef compute(x: int) -> int:\n    return x * 2\n```"


def test_extract_public_signatures_strips_bodies():
    code = """
class User:
    name: str
    age: int = 0
    def greet(self, prefix: str = "hi") -> str:
        msg = f"{prefix} {self.name}"
        return msg.upper()

async def fetch_all(limit: int = 10) -> list:
    data = []
    for i in range(limit):
        data.append(i)
    return data
"""
    sigs = SwarmGraphBuilder._extract_public_signatures(code)
    assert "class User:" in sigs
    assert "name: str" in sigs
    assert "def greet(self, prefix: str='hi') -> str: ..." in sigs
    assert "async def fetch_all(limit: int=10) -> list: ..." in sigs
    assert "msg.upper()" not in sigs
    assert "data.append(i)" not in sigs


def test_relevant_installed_packages_is_trimmed():
    llm = CountingMockLLM()
    builder = SwarmGraphBuilder(llm=llm)
    trimmed = builder._relevant_installed_packages("import httpx\nimport os\n")
    assert len(trimmed) < len(builder.installed_packages)
    assert "httpx" in trimmed


def test_skip_architect_and_use_repo_tests_reduce_llm_calls(tmp_path: Path):
    (tmp_path / "svc.py").write_text("def compute(x):\n    return x * 2\n")
    llm = CountingMockLLM()
    builder = SwarmGraphBuilder(
        llm=llm,
        skip_architect=True,
        use_repo_tests=True,
    )
    wf = builder.build(with_checkpointer=False)
    final_state = wf.invoke({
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
    assert final_state["status"] == "COMPLETED"
    # Only transpiler (1) + reviewer (1) = 2 calls instead of 4!
    assert len(llm.calls) == 2


def test_deterministic_first_skips_llm_when_clean(tmp_path: Path):
    (tmp_path / "clean.py").write_text("from typing import Optional\ndef double(x: Optional[int]) -> int:\n    return (x or 0) * 2\n")
    llm = CountingMockLLM()
    builder = SwarmGraphBuilder(
        llm=llm,
        skip_architect=True,
        use_repo_tests=True,
        deterministic_first=True,
    )
    wf = builder.build(with_checkpointer=False)
    final_state = wf.invoke({
        "project_path": str(tmp_path),
        "target_stack": "python_39_to_312",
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
    assert final_state["status"] == "COMPLETED"
    # 0 transpiler calls! Only reviewer PR summary (1 call)
    assert len(llm.calls) == 1
    assert "int | None" in final_state["completed_files"][0]["migrated_code"]
    assert any("Deterministic-first PASSED" in l["message"] for l in final_state["logs"])

