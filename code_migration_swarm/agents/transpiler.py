"""
agents/transpiler.py
--------------------
Transpiler Agent: transforms legacy synchronous, untyped code into modern,
fully typed, asynchronous Python 3.12+ code adhering to the architecture blueprint.
"""

from typing import Dict, Any, List, Optional
from ..llm_client import LLMClient, extract_code_block


class TranspilerAgent:
    SYSTEM_PROMPT = """You are an elite Senior Staff Python Engineer specializing in automated code transpilation and refactoring.
Your job is to rewrite legacy Python code into clean, modern, production-grade Python 3.12+ code WITHOUT breaking existing callers.

Mandatory Guidelines:
1. Always output complete, self-contained Python code in a single ```python ... ``` block.
2. Fully type-annotate every function argument and return type using standard Python typing (and optional Pydantic v2 only when backward compatibility is preserved).
3. BACKWARD-COMPATIBILITY CONTRACT (CRITICAL):
   - Preserve exact class names, function names, attribute names, and default argument values.
   - Preserve POSITIONAL construction of classes! Prefer `@dataclass` (which supports both positional AND keyword args) instead of Pydantic `BaseModel` (which rejects positional args). If you must use `BaseModel`, support positional args via a custom `__init__`.
   - Preserve exact RETURN TYPES! If a legacy function returns a `dict`, keep returning a `dict` (never replace a dict return with a non-subscriptable object).
   - If a legacy function returns an object with `.to_dict()`, keep `.to_dict()`.
   - Keep function-local (lazy) imports inside their original functions; do NOT hoist them to module top-level.
   - Replace hand-rolled boilerplate with shorter stdlib or already-installed library equivalents when behavior is identical.
4. Replace synchronous blocking operations (time.sleep, requests.get) with native async equivalents (asyncio.sleep, httpx.AsyncClient). Keep pure CPU/in-memory methods synchronous unless they perform I/O.
5. ENVIRONMENT-AWARE IMPORTS (CRITICAL):
   - ONLY import Python standard library modules OR packages explicitly listed in the Installed Environment Packages section below.
   - NEVER assume an uninstalled async third-party library exists (e.g., if `aiosqlite`, `asyncpg`, `aiofiles`, or `aiohttp` is NOT listed, keep the stdlib/installed sync library and wrap blocking calls with `asyncio.to_thread(...)` or keep it synchronous).
6. When calling imported dependency modules, match their EXACT signatures and `async/await` status provided in the Migrated Dependencies context.
7. Do NOT leave TODOs or placeholders; implement complete working logic.
8. Return ONLY the code block and brief docstring comments inside the code."""

    def __init__(self, llm: LLMClient):
        self.llm = llm

    def transpile(
        self,
        file_path: str,
        source_code: str,
        migration_plan: str,
        ast_analysis: Dict[str, Any],
        dependency_context: str = "",
        installed_packages: Optional[List[str]] = None,
        upgrade_rules_context: str = "",
    ) -> str:
        dep_section = (
            f"\nAlready-Migrated Dependency Modules (match their EXACT signatures, constructors, return types, and async/sync definitions):\n{dependency_context}\n"
            if dependency_context
            else ""
        )
        env_section = (
            f"\nInstalled Environment Packages (ONLY use Python stdlib or these packages; if an async driver is absent, use `asyncio.to_thread`):\n{', '.join(installed_packages)}\n"
            if installed_packages
            else ""
        )
        rules_section = f"\n{upgrade_rules_context}\n" if upgrade_rules_context else ""
        user_prompt = f"""Target File: {file_path}

Architectural Migration Blueprint:
{migration_plan}
{env_section}{rules_section}{dep_section}
Legacy Source Code:
```python
{source_code}
```

Generate the fully modernized, typed, backward-compatible replacement Python code."""

        raw_output = self.llm.invoke(self.SYSTEM_PROMPT, user_prompt, temperature=0.1)
        return extract_code_block(raw_output)
