"""
graph.py
--------
Assembles the cyclic multi-agent StateGraph in LangGraph.
Implements topological module sequencing, self-healing compiler/test loops,
and human-in-the-loop interruption checkpoints.
"""

import ast
from pathlib import Path
from typing import Dict, Any, List, Literal, Optional
from datetime import datetime
from importlib.metadata import distributions

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver

from .state import MigrationState
from .ast_analyzer import CodeASTAnalyzer
from .llm_client import LLMClient
from .sandbox import ExecutionSandbox
from .dependency_updater import (
    compute_dependency_changes,
    check_dependency_conflicts,
    format_dependency_report,
)
from .upgrade_rules import UpgradeProfile, scan_source_with_profile, format_rules_for_prompt
from .checkpoint_store import MigrationCheckpointStore
from .env_manager import ManagedEnv
from .chunker import split_module_into_chunks, is_valid_python, reassemble_chunks
from .agents import (
    ArchitectAgent,
    TranspilerAgent,
    TestSynthesizerAgent,
    SelfHealerAgent,
    ReviewerAgent,
)


class SwarmGraphBuilder:
    """
    Constructs and compiles the LangGraph StateGraph for autonomous code migration.
    """

    COMMON_TARGET_PACKAGES = {
        "pydantic", "httpx", "sqlalchemy", "fastapi",
        "aiofiles", "aiosqlite", "asyncpg", "aiohttp", "pytest",
    }

    def __init__(
        self,
        llm: LLMClient,
        timeout_seconds: int = 25,
        upgrade_profile: Optional[UpgradeProfile] = None,
        check_dep_conflicts: bool = False,
        checkpoint_path: Optional[str] = None,
        resume: bool = False,
        max_file_failures_before_reset: int = 2,
        skip_architect: bool = False,
        use_repo_tests: bool = False,
        target_env: Optional[ManagedEnv] = None,
        test_cmd: Optional[str] = None,
        chunk_threshold_lines: int = 600,
    ):
        self.llm = llm
        self.target_env = target_env
        self.test_cmd = test_cmd
        self.chunk_threshold_lines = chunk_threshold_lines
        target_py = str(target_env.python_bin) if target_env else None
        self.sandbox = ExecutionSandbox(timeout_seconds=timeout_seconds, python_bin=target_py, test_cmd=test_cmd)
        self.architect = ArchitectAgent(llm)
        self.transpiler = TranspilerAgent(llm)
        self.test_synthesizer = TestSynthesizerAgent(llm)
        self.self_healer = SelfHealerAgent(llm)
        self.reviewer = ReviewerAgent(llm)
        self.installed_packages = (
            target_env.get_installed_packages() if target_env else self._discover_installed_packages()
        )
        self.upgrade_profile = upgrade_profile
        self.check_dep_conflicts = check_dep_conflicts
        self.checkpoint = MigrationCheckpointStore(Path(checkpoint_path)) if checkpoint_path else None
        self.resume = resume
        self.max_file_failures_before_reset = max_file_failures_before_reset
        self.skip_architect = skip_architect
        self.use_repo_tests = use_repo_tests

    @staticmethod
    def _extract_public_signatures(source_code: str) -> str:
        """Extract compact AST class/function signatures (no bodies) to avoid O(N^2) prompt bloat."""
        try:
            tree = ast.parse(source_code)
        except SyntaxError:
            return "\n".join(source_code.splitlines()[:20])

        lines: List[str] = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                bases = f"({', '.join(ast.unparse(b) for b in node.bases)})" if node.bases else ""
                lines.append(f"class {node.name}{bases}:")
                body_added = False
                for item in node.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        lines.append(f"    {ast.unparse(item)}")
                        body_added = True
                    elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        prefix = "async def" if isinstance(item, ast.AsyncFunctionDef) else "def"
                        ret = f" -> {ast.unparse(item.returns)}" if item.returns else ""
                        lines.append(f"    {prefix} {item.name}({ast.unparse(item.args)}){ret}: ...")
                        body_added = True
                if not body_added:
                    lines.append("    ...")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
                lines.append(f"{prefix} {node.name}({ast.unparse(node.args)}){ret}: ...")
        return "\n".join(lines) if lines else "# (no public classes or functions)"

    def _relevant_installed_packages(self, source_code: str) -> List[str]:
        """Trim installed package list to only imports used by this file + common async targets."""
        imported: set = set()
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
        keep = imported | self.COMMON_TARGET_PACKAGES
        return [pkg for pkg in self.installed_packages if pkg.replace("_", "-") in keep]

    @staticmethod
    def _discover_installed_packages() -> List[str]:
        """Dynamically lists installed packages in the active Python environment for any repo."""
        names = set()
        for dist in distributions():
            name = (dist.metadata.get("Name") or "").strip().lower()
            if name:
                names.add(name)
        return sorted(names)

    def _log(self, state: MigrationState, node: str, message: str, level: str = "INFO"):
        logs = state.get("logs", [])
        logs.append({
            "timestamp": datetime.now().isoformat(),
            "node": node,
            "message": message,
            "level": level
        })
        state["logs"] = logs

    # --- Node 1: AST Analyzer Node ---
    def ast_analyzer_node(self, state: MigrationState) -> Dict[str, Any]:
        project_path = state["project_path"]
        analyzer = CodeASTAnalyzer(project_path)

        dep_graph = analyzer.build_dependency_graph()
        order = analyzer.get_migration_order()

        if not order:
            # Fallback if no files found
            py_files = [str(p.relative_to(project_path)) for p in Path(project_path).rglob("*.py") if not p.name.startswith(".")]
            order = py_files or ["service.py"]

        # Load completed files from disk checkpoint when resuming so we only re-run failed/pending files
        completed_from_ckpt: List[Dict[str, Any]] = []
        pending_order = list(order)
        if self.resume and self.checkpoint:
            completed_paths = self.checkpoint.get_completed_paths()
            completed_from_ckpt = [
                r for r in self.checkpoint.get_completed_records()
                if r.get("file_path") in order
            ]
            pending_order = [f for f in order if f not in completed_paths]
            self._log(
                state,
                "ast_analyzer_node",
                f"Resuming from checkpoint: skipping {len(order) - len(pending_order)} completed file(s), "
                f"{len(pending_order)} pending/failed.",
            )
            if not pending_order:
                return {
                    "dependency_graph": dep_graph,
                    "files_to_migrate": order,
                    "current_file_idx": len(order),
                    "current_file": "",
                    "source_code": "",
                    "completed_files": completed_from_ckpt,
                    "status": "ALL_ALREADY_COMPLETED",
                    "logs": state.get("logs", []),
                }

        current_file = pending_order[0]
        full_path = Path(project_path) / current_file
        source_code = full_path.read_text(encoding="utf-8") if full_path.exists() else ""
        ast_result = analyzer.analyze_file(full_path) if full_path.exists() else None

        if self.checkpoint and self.checkpoint.should_force_legacy_reset(
            current_file, self.max_file_failures_before_reset
        ):
            self._log(
                state,
                "ast_analyzer_node",
                f"Multiple prior failures on '{current_file}' — forcing fresh migration from legacy source.",
                level="WARNING",
            )
            self.checkpoint.clear_file(current_file)

        self._log(state, "ast_analyzer_node", f"Discovered {len(order)} modules. Migration order: {', '.join(pending_order)}")

        return {
            "dependency_graph": dep_graph,
            "files_to_migrate": pending_order,
            "current_file_idx": 0,
            "current_file": current_file,
            "source_code": source_code,
            "ast_analysis": ast_result.model_dump() if ast_result else {},
            "completed_files": completed_from_ckpt,
            "migrated_code": None,
            "synthesized_tests": None,
            "migration_plan": None,
            "sandbox_results": None,
            "status": "ANALYZING",
            "retry_count": 0,
            "logs": state.get("logs", [])
        }

    @staticmethod
    def _is_pure_reexport_init(file_path: str, source_code: str) -> bool:
        """True if __init__.py contains only imports, docstrings, and metadata constants."""
        if Path(file_path).name != "__init__.py":
            return False
        try:
            tree = ast.parse(source_code)
        except SyntaxError:
            return False
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue  # docstring
            if isinstance(node, ast.Assign):
                # Allow simple metadata assignments like __all__, __version__
                if all(isinstance(t, ast.Name) for t in node.targets):
                    continue
            return False
        return True

    # --- Node 2: Architect Node ---
    def architect_node(self, state: MigrationState) -> Dict[str, Any]:
        file_path = state["current_file"]
        source_code = state["source_code"]
        ast_info = state.get("ast_analysis") or {}
        target_stack = state.get("target_stack", "python_legacy_to_async_fastapi")

        if self._is_pure_reexport_init(file_path, source_code):
            self._log(state, "architect_node", f"Preserving pure re-export '{file_path}' unchanged (no LLM rewrite needed)")
            return {
                "migration_plan": "Preserve pure re-export __init__.py unchanged.",
                "status": "ARCHITECTING",
                "logs": state.get("logs", []),
            }

        if self.skip_architect:
            summary = ast_info.get("summary", "Modernize typing, async I/O, and preserve public contracts.")
            self._log(state, "architect_node", f"Skipped LLM architect call for '{file_path}' (skip_architect=True)")
            return {
                "migration_plan": f"Compact AST plan: {summary} Preserve exact signatures, positional constructors, and return types.",
                "status": "ARCHITECTING",
                "logs": state.get("logs", []),
            }

        self._log(state, "architect_node", f"Designing migration blueprint for '{file_path}'")
        plan = self.architect.plan_migration(file_path, source_code, ast_info, target_stack)

        return {
            "migration_plan": plan,
            "status": "ARCHITECTING",
            "logs": state.get("logs", [])
        }

    # --- Node 3: Transpiler Node ---
    def transpiler_node(self, state: MigrationState) -> Dict[str, Any]:
        file_path = state["current_file"]
        source_code = state["source_code"]
        plan = state.get("migration_plan") or ""
        ast_info = state.get("ast_analysis") or {}

        if self._is_pure_reexport_init(file_path, source_code):
            self._log(state, "transpiler_node", f"Keeping pure re-export '{file_path}' intact")
            return {
                "migrated_code": source_code,
                "status": "TRANSPILING",
                "logs": state.get("logs", []),
            }

        # Optimization 1: Pass ONLY direct dependencies as compact AST signatures (no bodies!)
        direct_deps = set((state.get("dependency_graph") or {}).get(file_path, []))
        completed_by_path = {c["file_path"]: c for c in state.get("completed_files", [])}
        dep_sections = []
        for dep_path in sorted(direct_deps):
            if dep_path in completed_by_path:
                sigs = self._extract_public_signatures(completed_by_path[dep_path]["migrated_code"])
                dep_sections.append(f"### {dep_path} (signatures)\n```python\n{sigs}\n```")
        dep_context = "\n\n".join(dep_sections)

        rules_context = ""
        if self.upgrade_profile:
            findings = scan_source_with_profile(source_code, self.upgrade_profile)
            rules_context = format_rules_for_prompt(self.upgrade_profile, findings)
            if findings:
                self._log(
                    state,
                    "transpiler_node",
                    f"Matched {len(findings)} upgrade rule(s) in '{file_path}' (profile={self.upgrade_profile.name})",
                )

        # Optimization 2: Send only relevant installed packages instead of full pip freeze
        relevant_pkgs = self._relevant_installed_packages(source_code)

        line_count = len(source_code.splitlines())
        if line_count > self.chunk_threshold_lines:
            chunks = split_module_into_chunks(source_code, max_chunk_lines=350)
            self._log(
                state,
                "transpiler_node",
                f"Large file '{file_path}' ({line_count} lines) — chunked into {len(chunks)} AST blocks.",
            )
            header_ctx = chunks[0]["code"] if chunks and chunks[0]["kind"] == "header" else ""
            migrated_parts: List[str] = []
            for idx, chunk in enumerate(chunks, 1):
                if chunk["kind"] == "header":
                    migrated_parts.append(chunk["code"])
                    continue
                chunk_plan = (
                    f"{plan}\n\nIMPORTANT: This is chunk {idx}/{len(chunks)} of '{file_path}'. "
                    "Output ONLY the migrated code for this chunk (do NOT repeat module imports)."
                )
                chunk_dep_ctx = (
                    f"{dep_context}\n\n### Current File Header\n```python\n{header_ctx}\n```"
                    if header_ctx
                    else dep_context
                )
                out = self.transpiler.transpile(
                    f"{file_path}#chunk{idx}",
                    chunk["code"],
                    chunk_plan,
                    ast_info,
                    dependency_context=chunk_dep_ctx,
                    installed_packages=relevant_pkgs,
                    upgrade_rules_context=rules_context,
                )
                if out and is_valid_python(out):
                    migrated_parts.append(out)
                else:
                    self._log(
                        state,
                        "transpiler_node",
                        f"Chunk {idx}/{len(chunks)} of '{file_path}' failed AST check — keeping legacy chunk.",
                        level="WARNING",
                    )
                    migrated_parts.append(chunk["code"])
            migrated = reassemble_chunks(migrated_parts)
            if not is_valid_python(migrated):
                migrated = source_code
        else:
            self._log(state, "transpiler_node", f"Transpiling '{file_path}' to modern async/typed code")
            migrated = self.transpiler.transpile(
                file_path,
                source_code,
                plan,
                ast_info,
                dependency_context=dep_context,
                installed_packages=relevant_pkgs,
                upgrade_rules_context=rules_context,
            )

        return {
            "migrated_code": migrated,
            "status": "TRANSPILING",
            "logs": state.get("logs", [])
        }

    # --- Node 4: Test Synthesizer Node ---
    def test_synthesizer_node(self, state: MigrationState) -> Dict[str, Any]:
        file_path = state["current_file"]
        legacy_code = state["source_code"]
        modern_code = state.get("migrated_code") or ""

        if self._is_pure_reexport_init(file_path, legacy_code):
            p = Path(file_path)
            pkg_mod = ".".join(p.parts[:-1])
            smoke_test = f"import {pkg_mod}\n\ndef test_package_import():\n    assert {pkg_mod} is not None\n" if pkg_mod else "def test_noop():\n    assert True\n"
            self._log(state, "test_synthesizer_node", f"Generated import smoke test for re-export '{file_path}'")
            return {
                "synthesized_tests": smoke_test,
                "status": "SYNTHESIZING_TESTS",
                "logs": state.get("logs", []),
            }

        # Optimization 3: Skip LLM test synthesis when repo tests are used
        if self.use_repo_tests:
            p = Path(file_path)
            mod_name = ".".join(p.parts[:-1]) if p.name == "__init__.py" else ".".join(p.with_suffix("").parts)
            smoke_test = f"import {mod_name}\n\ndef test_module_imports():\n    assert {mod_name} is not None\n" if mod_name else "def test_noop():\n    assert True\n"
            self._log(state, "test_synthesizer_node", f"Skipped LLM test synthesis for '{file_path}' (use_repo_tests=True)")
            return {
                "synthesized_tests": smoke_test,
                "status": "SYNTHESIZING_TESTS",
                "logs": state.get("logs", []),
            }

        self._log(state, "test_synthesizer_node", f"Synthesizing pytest test suite for '{file_path}'")
        tests = self.test_synthesizer.synthesize_tests(file_path, legacy_code, modern_code)

        return {
            "synthesized_tests": tests,
            "status": "SYNTHESIZING_TESTS",
            "logs": state.get("logs", [])
        }

    # --- Node 5: Sandbox Execution Node ---
    def sandbox_execution_node(self, state: MigrationState) -> Dict[str, Any]:
        file_path = state["current_file"]
        migrated_code = state.get("migrated_code") or ""
        test_code = state.get("synthesized_tests") or ""

        # Seed sandbox with unmigrated sibling files so circular imports resolve cleanly,
        # then overlay already-migrated modules on top.
        dep_files = {}
        project_path = state.get("project_path", "")
        if project_path:
            for rel_file in state.get("files_to_migrate", []):
                if rel_file == file_path:
                    continue
                disk_file = Path(project_path) / rel_file
                if disk_file.exists():
                    dep_files[rel_file] = disk_file.read_text(encoding="utf-8")
        for comp in state.get("completed_files", []):
            dep_files[comp["file_path"]] = comp["migrated_code"]

        self._log(state, "sandbox_execution_node", f"Executing pytest suite in sandbox for '{file_path}'")
        res = self.sandbox.evaluate_code_and_tests(
            migrated_code=migrated_code,
            module_name=file_path,
            test_code=test_code,
            dependency_files=dep_files
        )

        outcome_msg = f"Sandbox result: {'PASSED' if res.success else 'FAILED'} (Passed: {res.tests_passed}, Failed: {res.tests_failed})"
        self._log(state, "sandbox_execution_node", outcome_msg, level="INFO" if res.success else "WARNING")

        return {
            "sandbox_results": res.model_dump(),
            "status": "SANDBOX_EVALUATED",
            "logs": state.get("logs", [])
        }

    # --- Node 6: Self-Healer Node (Cycle) ---
    def self_healer_node(self, state: MigrationState) -> Dict[str, Any]:
        file_path = state["current_file"]
        current_code = state.get("migrated_code") or ""
        test_code = state.get("synthesized_tests") or ""
        sandbox_res = state.get("sandbox_results") or {}
        error_summary = sandbox_res.get("error_summary") or sandbox_res.get("stderr") or "Unknown error"
        retries = state.get("retry_count", 0) + 1

        self._log(state, "self_healer_node", f"Self-healing '{file_path}' (Attempt {retries}/{state.get('max_retries', 3)})", level="WARNING")
        repaired_code = self.self_healer.repair(
            file_path,
            current_code,
            test_code,
            error_summary,
            retries,
            installed_packages=self._relevant_installed_packages(current_code),
        )

        return {
            "migrated_code": repaired_code,
            "retry_count": retries,
            "self_healing_feedback": error_summary,
            "status": "SELF_HEALING",
            "logs": state.get("logs", [])
        }

    # --- Node 7: Human Review Node (HITL) ---
    def human_review_node(self, state: MigrationState) -> Dict[str, Any]:
        file_path = state["current_file"]
        sandbox_res = state.get("sandbox_results") or {}
        error_summary = sandbox_res.get("error_summary") or sandbox_res.get("stderr") or "Exceeded retry limit"
        if self.checkpoint and file_path:
            fail_count = self.checkpoint.mark_failed(file_path, error_summary)
            self._log(
                state,
                "human_review_node",
                f"Persisted failure #{fail_count} for '{file_path}' in checkpoint.",
                level="WARNING",
            )
        self._log(state, "human_review_node", f"Human review requested for '{file_path}' after exceeding retry limit", level="CAUTION")
        return {
            "human_approval_required": True,
            "status": "WAITING_APPROVAL",
            "logs": state.get("logs", [])
        }

    # --- Node 8: Module Completed Node ---
    def module_completed_node(self, state: MigrationState) -> Dict[str, Any]:
        current_idx = state.get("current_file_idx", 0)
        files = state.get("files_to_migrate", [])
        file_path = state["current_file"]
        legacy_code = state["source_code"]
        modern_code = state.get("migrated_code") or ""
        tests = state.get("synthesized_tests") or ""
        sandbox_res = state.get("sandbox_results") or {}

        diff = self.reviewer.compute_diff(file_path, legacy_code, modern_code)
        record = {
            "file_path": file_path,
            "legacy_code": legacy_code,
            "migrated_code": modern_code,
            "synthesized_tests": tests,
            "diff": diff,
            "retries": state.get("retry_count", 0),
            "tests_passed": sandbox_res.get("tests_passed", 0)
        }
        if self.checkpoint:
            self.checkpoint.mark_completed(record)

        completed = list(state.get("completed_files", []))
        completed.append(record)

        next_idx = current_idx + 1
        self._log(state, "module_completed_node", f"Module '{file_path}' migrated successfully! ({next_idx}/{len(files)})")

        updates: Dict[str, Any] = {
            "completed_files": completed,
            "current_file_idx": next_idx,
            "retry_count": 0,
            "human_approval_required": False,
            "status": "MODULE_COMPLETED",
            "logs": state.get("logs", [])
        }

        # If more files remain, prepare next file
        if next_idx < len(files):
            next_file = files[next_idx]
            project_path = state["project_path"]
            full_path = Path(project_path) / next_file
            analyzer = CodeASTAnalyzer(project_path)

            updates["current_file"] = next_file
            updates["source_code"] = full_path.read_text(encoding="utf-8") if full_path.exists() else ""
            updates["ast_analysis"] = analyzer.analyze_file(full_path).model_dump() if full_path.exists() else {}
            updates["migrated_code"] = None
            updates["synthesized_tests"] = None
            updates["migration_plan"] = None
            updates["sandbox_results"] = None

        return updates

    # --- Node 9: PR Generator Node ---
    def pr_generator_node(self, state: MigrationState) -> Dict[str, Any]:
        completed = state.get("completed_files", [])
        all_files = state.get("dependency_graph") or {}
        total = max(len(all_files), len(state.get("files_to_migrate", [])))
        project_path = state.get("project_path", "")

        if len(completed) == 0:
            final_status = "FAILED"
        elif len(completed) < total:
            final_status = "PARTIAL_FAILURE"
        else:
            final_status = "COMPLETED"

        existing_req_path = Path(project_path) / "requirements.txt" if project_path else None
        existing_req = (
            existing_req_path.read_text(encoding="utf-8")
            if existing_req_path and existing_req_path.exists()
            else ""
        )
        target_versions = self.upgrade_profile.target_versions if self.upgrade_profile else None
        dep_changes = compute_dependency_changes(
            completed,
            existing_requirements_text=existing_req,
            target_versions=target_versions,
        )
        if self.check_dep_conflicts:
            conflict_res = check_dependency_conflicts(dep_changes.get("updated_requirements", ""))
            dep_changes["conflict_check"] = conflict_res
            if not conflict_res.get("ok") and final_status == "COMPLETED":
                final_status = "PARTIAL_FAILURE"
        dep_report = format_dependency_report(dep_changes)

        # Final whole-repo verification pass to catch stale circular-import mismatches
        final_verify_note = ""
        if final_status == "COMPLETED" and self.test_cmd and completed:
            last = completed[-1]
            others = {c["file_path"]: c["migrated_code"] for c in completed[:-1]}
            v_res = self.sandbox.evaluate_code_and_tests(
                migrated_code=last["migrated_code"],
                module_name=last["file_path"],
                test_code=last.get("synthesized_tests") or "def test_noop(): pass\n",
                dependency_files=others,
            )
            if not v_res.success:
                final_status = "PARTIAL_FAILURE"
                final_verify_note = f"\n\n### Final Whole-Repo Verification: FAILED\n```\n{v_res.error_summary or v_res.stderr}\n```\n"
            else:
                final_verify_note = f"\n\n### Final Whole-Repo Verification: PASSED ({v_res.tests_passed} tests)\n"

        self._log(
            state,
            "pr_generator_node",
            f"Generating Pull Request summary for {len(completed)}/{total} migrated files (status={final_status})",
            level="INFO" if final_status == "COMPLETED" else "WARNING",
        )
        pr_text = self.reviewer.generate_pr_summary(project_path, completed) + dep_report + final_verify_note

        return {
            "pr_summary": pr_text,
            "dependency_changes": dep_changes,
            "status": final_status,
            "logs": state.get("logs", [])
        }

    # --- Conditional Edge Routers ---
    def route_after_sandbox(self, state: MigrationState) -> Literal["module_completed_node", "self_healer_node", "human_review_node"]:
        sandbox_res = state.get("sandbox_results") or {}
        if sandbox_res.get("success", False):
            return "module_completed_node"

        retries = state.get("retry_count", 0)
        max_retries = state.get("max_retries", 3)

        if retries < max_retries:
            return "self_healer_node"
        else:
            return "human_review_node"

    def route_after_module_completed(self, state: MigrationState) -> Literal["architect_node", "pr_generator_node"]:
        idx = state.get("current_file_idx", 0)
        total = len(state.get("files_to_migrate", []))
        if idx < total:
            return "architect_node"
        return "pr_generator_node"

    def route_after_human_review(self, state: MigrationState) -> Literal["module_completed_node", "pr_generator_node"]:
        if state.get("human_approved", False):
            return "module_completed_node"
        return "pr_generator_node"

    def route_after_ast_analyzer(self, state: MigrationState) -> Literal["architect_node", "pr_generator_node"]:
        if state.get("status") == "ALL_ALREADY_COMPLETED":
            return "pr_generator_node"
        return "architect_node"

    # --- Graph Assembly ---
    def build(self, with_checkpointer: bool = True):
        workflow = StateGraph(MigrationState)

        # Add Nodes
        workflow.add_node("ast_analyzer_node", self.ast_analyzer_node)
        workflow.add_node("architect_node", self.architect_node)
        workflow.add_node("transpiler_node", self.transpiler_node)
        workflow.add_node("test_synthesizer_node", self.test_synthesizer_node)
        workflow.add_node("sandbox_execution_node", self.sandbox_execution_node)
        workflow.add_node("self_healer_node", self.self_healer_node)
        workflow.add_node("human_review_node", self.human_review_node)
        workflow.add_node("module_completed_node", self.module_completed_node)
        workflow.add_node("pr_generator_node", self.pr_generator_node)

        # Standard Sequential Edges
        workflow.add_edge(START, "ast_analyzer_node")
        workflow.add_conditional_edges(
            "ast_analyzer_node",
            self.route_after_ast_analyzer,
            {
                "architect_node": "architect_node",
                "pr_generator_node": "pr_generator_node",
            },
        )
        workflow.add_edge("architect_node", "transpiler_node")
        workflow.add_edge("transpiler_node", "test_synthesizer_node")
        workflow.add_edge("test_synthesizer_node", "sandbox_execution_node")

        # Cyclic Self-Healing Loop Edge
        workflow.add_edge("self_healer_node", "sandbox_execution_node")

        # Conditional Branching after Sandbox
        workflow.add_conditional_edges(
            "sandbox_execution_node",
            self.route_after_sandbox,
            {
                "module_completed_node": "module_completed_node",
                "self_healer_node": "self_healer_node",
                "human_review_node": "human_review_node"
            }
        )

        # Conditional Branching after Module Completed (Next module vs Finish)
        workflow.add_conditional_edges(
            "module_completed_node",
            self.route_after_module_completed,
            {
                "architect_node": "architect_node",
                "pr_generator_node": "pr_generator_node"
            }
        )

        # Conditional Branching after Human Review
        workflow.add_conditional_edges(
            "human_review_node",
            self.route_after_human_review,
            {
                "module_completed_node": "module_completed_node",
                "pr_generator_node": "pr_generator_node"
            }
        )

        workflow.add_edge("pr_generator_node", END)

        checkpointer = MemorySaver() if with_checkpointer else None
        interrupts = ["human_review_node"] if with_checkpointer else []
        return workflow.compile(
            checkpointer=checkpointer,
            interrupt_before=interrupts
        )
