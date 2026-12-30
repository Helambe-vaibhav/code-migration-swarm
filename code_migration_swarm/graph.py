"""
graph.py
--------
Thin, readable LangGraph StateGraph orchestrator for code-migration-swarm.
AST analysis, environment management, chunking, checkpointing, and dependency
updates live in their own focused modules.
"""

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from .agents import (
    ArchitectAgent,
    ReviewerAgent,
    SelfHealerAgent,
    TestSynthesizerAgent,
    TranspilerAgent,
)
from .ast_analyzer import CodeASTAnalyzer, extract_public_signatures, is_pure_reexport_init, run_ruff_prepass
from .checkpoint_store import MigrationCheckpointStore
from .chunker import transpile_file_in_chunks
from .config import SwarmConfig
from .dependency_updater import (
    check_dependency_conflicts,
    compute_dependency_changes,
    format_dependency_report,
)
from .env_manager import ManagedEnv, discover_installed_packages, filter_relevant_packages
from .llm_client import LLMClient
from .sandbox import ExecutionSandbox
from .state import MigrationState
from .upgrade_rules import UpgradeProfile, format_rules_for_prompt, scan_source_with_profile


class SwarmGraphBuilder:
    """Constructs and compiles the cyclic LangGraph StateGraph for code migration."""

    _extract_public_signatures = staticmethod(extract_public_signatures)
    _is_pure_reexport_init = staticmethod(is_pure_reexport_init)

    def __init__(
        self,
        llm: LLMClient,
        config: Optional[SwarmConfig] = None,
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
        deterministic_first: bool = False,
    ):
        self.llm = llm
        self.config = config or SwarmConfig(
            timeout_seconds=timeout_seconds,
            upgrade_profile=upgrade_profile,
            check_dep_conflicts=check_dep_conflicts,
            checkpoint_path=checkpoint_path,
            resume=resume,
            max_file_failures_before_reset=max_file_failures_before_reset,
            skip_architect=skip_architect,
            use_repo_tests=use_repo_tests,
            target_env=target_env,
            test_cmd=test_cmd,
            chunk_threshold_lines=chunk_threshold_lines,
            deterministic_first=deterministic_first,
        )
        c = self.config
        target_py = str(c.target_env.python_bin) if c.target_env else None
        self.sandbox = ExecutionSandbox(timeout_seconds=c.timeout_seconds, python_bin=target_py, test_cmd=c.test_cmd)
        self.architect = ArchitectAgent(llm)
        self.transpiler = TranspilerAgent(llm)
        self.test_synthesizer = TestSynthesizerAgent(llm)
        self.self_healer = SelfHealerAgent(llm)
        self.reviewer = ReviewerAgent(llm)
        self.installed_packages = c.target_env.get_installed_packages() if c.target_env else discover_installed_packages()
        self.checkpoint = MigrationCheckpointStore(Path(c.checkpoint_path)) if c.checkpoint_path else None

    def _relevant_installed_packages(self, source_code: str) -> List[str]:
        return filter_relevant_packages(source_code, self.installed_packages)

    @staticmethod
    def _log(state: MigrationState, node: str, message: str, level: str = "INFO"):
        logs = state.get("logs", [])
        logs.append({"timestamp": datetime.now().isoformat(), "node": node, "message": message, "level": level})
        state["logs"] = logs

    @staticmethod
    def _module_smoke_test(file_path: str) -> str:
        p = Path(file_path)
        mod = ".".join(p.parts[:-1]) if p.name == "__init__.py" else ".".join(p.with_suffix("").parts)
        return f"import {mod}\n\ndef test_module_imports():\n    assert {mod} is not None\n" if mod else "def test_noop():\n    assert True\n"

    # --- Nodes ---
    def ast_analyzer_node(self, state: MigrationState) -> Dict[str, Any]:
        project_path = state["project_path"]
        analyzer = CodeASTAnalyzer(project_path)
        dep_graph = analyzer.build_dependency_graph()
        order = analyzer.get_migration_order() or [
            str(p.relative_to(project_path)) for p in Path(project_path).rglob("*.py") if not p.name.startswith(".")
        ] or ["service.py"]

        completed_from_ckpt: List[Dict[str, Any]] = []
        pending_order = list(order)
        if self.config.resume and self.checkpoint:
            done_paths = self.checkpoint.get_completed_paths()
            completed_from_ckpt = [r for r in self.checkpoint.get_completed_records() if r.get("file_path") in order]
            pending_order = [f for f in order if f not in done_paths]
            self._log(state, "ast_analyzer_node", f"Resuming: skipping {len(order) - len(pending_order)} completed, {len(pending_order)} pending.")
            if not pending_order:
                return {
                    "dependency_graph": dep_graph, "files_to_migrate": order,
                    "current_file_idx": len(order), "current_file": "", "source_code": "",
                    "completed_files": completed_from_ckpt, "status": "ALL_ALREADY_COMPLETED",
                    "logs": state.get("logs", []),
                }

        current_file = pending_order[0]
        full_path = Path(project_path) / current_file
        source_code = full_path.read_text(encoding="utf-8") if full_path.exists() else ""
        ast_result = analyzer.analyze_file(full_path) if full_path.exists() else None

        if self.checkpoint and self.checkpoint.should_force_legacy_reset(current_file, self.config.max_file_failures_before_reset):
            self._log(state, "ast_analyzer_node", f"Multiple prior failures on '{current_file}' — forcing fresh migration from legacy source.", "WARNING")
            self.checkpoint.clear_file(current_file)

        self._log(state, "ast_analyzer_node", f"Discovered {len(order)} modules. Migration order: {', '.join(pending_order)}")
        return {
            "dependency_graph": dep_graph, "files_to_migrate": pending_order, "current_file_idx": 0,
            "current_file": current_file, "source_code": source_code,
            "ast_analysis": ast_result.model_dump() if ast_result else {},
            "completed_files": completed_from_ckpt, "migrated_code": None, "synthesized_tests": None,
            "migration_plan": None, "sandbox_results": None, "status": "ANALYZING", "retry_count": 0,
            "logs": state.get("logs", []),
        }

    def architect_node(self, state: MigrationState) -> Dict[str, Any]:
        fp, src = state["current_file"], state["source_code"]
        ast_info = state.get("ast_analysis") or {}
        if is_pure_reexport_init(fp, src):
            return {"migration_plan": "Preserve pure re-export __init__.py unchanged.", "status": "ARCHITECTING", "logs": state.get("logs", [])}
        if self.config.skip_architect:
            summary = ast_info.get("summary", "Modernize typing, async I/O, and preserve public contracts.")
            self._log(state, "architect_node", f"Skipped LLM architect call for '{fp}' (skip_architect=True)")
            return {"migration_plan": f"Compact AST plan: {summary} Preserve exact signatures, positional constructors, and return types.", "status": "ARCHITECTING", "logs": state.get("logs", [])}
        self._log(state, "architect_node", f"Designing migration blueprint for '{fp}'")
        plan = self.architect.plan_migration(fp, src, ast_info, state.get("target_stack", "python_legacy_to_async_fastapi"))
        return {"migration_plan": plan, "status": "ARCHITECTING", "logs": state.get("logs", [])}

    def transpiler_node(self, state: MigrationState) -> Dict[str, Any]:
        fp, src = state["current_file"], state["source_code"]
        plan, ast_info = state.get("migration_plan") or "", state.get("ast_analysis") or {}
        if is_pure_reexport_init(fp, src):
            return {"migrated_code": src, "status": "TRANSPILING", "logs": state.get("logs", [])}

        # Deterministic zero-token pre-pass (ruff UP, FURB, SIM, F401) before calling LLM
        ruffed = run_ruff_prepass(src, fp)
        if ruffed != src:
            delta = len(ruffed.splitlines()) - len(src.splitlines())
            self._log(state, "transpiler_node", f"Ruff pre-pass (UP,FURB,SIM,F401) simplified '{fp}' ({delta:+d} lines, 0 LLM tokens)")
            src = ruffed

        findings = scan_source_with_profile(src, self.config.upgrade_profile) if self.config.upgrade_profile else []
        rules_context = format_rules_for_prompt(self.config.upgrade_profile, findings) if self.config.upgrade_profile else ""

        # Hybrid deterministic-first gate: if ruff-modernized code has zero upgrade-rule hits
        # and passes the sandbox check in target_env, skip the LLM call completely (0 tokens!).
        if self.config.deterministic_first and not findings:
            dep_files = self._collect_sandbox_deps(state, fp)
            gate_res = self.sandbox.evaluate_code_and_tests(
                ruffed, fp, self._module_smoke_test(fp), dep_files
            )
            if gate_res.success:
                self._log(state, "transpiler_node", f"Deterministic-first PASSED for '{fp}' (0 LLM tokens used!)")
                return {"migrated_code": ruffed, "status": "TRANSPILING", "logs": state.get("logs", [])}
            self._log(
                state, "transpiler_node",
                f"Deterministic-first gate FAILED for '{fp}' — escalating to LLM ({gate_res.error_summary or 'check failed'})",
                "WARNING",
            )
            plan = f"{plan}\n\nDeterministic target-env failure to fix:\n{gate_res.error_summary or gate_res.stderr}"

        direct_deps = set((state.get("dependency_graph") or {}).get(fp, []))
        done_by_path = {c["file_path"]: c for c in state.get("completed_files", [])}
        dep_context = "\n\n".join(
            f"### {d} (signatures)\n```python\n{extract_public_signatures(done_by_path[d]['migrated_code'])}\n```"
            for d in sorted(direct_deps) if d in done_by_path
        )

        relevant_pkgs = self._relevant_installed_packages(src)
        if len(src.splitlines()) > self.config.chunk_threshold_lines:
            migrated = transpile_file_in_chunks(
                self.transpiler, fp, src, plan, ast_info, dep_context, relevant_pkgs, rules_context,
                log_fn=lambda msg, lvl="INFO": self._log(state, "transpiler_node", msg, lvl),
            )
        else:
            self._log(state, "transpiler_node", f"Transpiling '{fp}' to modern async/typed code")
            migrated = self.transpiler.transpile(
                fp, src, plan, ast_info, dependency_context=dep_context,
                installed_packages=relevant_pkgs, upgrade_rules_context=rules_context,
            )
        return {"migrated_code": migrated, "status": "TRANSPILING", "logs": state.get("logs", [])}

    def test_synthesizer_node(self, state: MigrationState) -> Dict[str, Any]:
        fp, legacy, modern = state["current_file"], state["source_code"], state.get("migrated_code") or ""
        if is_pure_reexport_init(fp, legacy) or self.config.use_repo_tests:
            return {"synthesized_tests": self._module_smoke_test(fp), "status": "SYNTHESIZING_TESTS", "logs": state.get("logs", [])}
        self._log(state, "test_synthesizer_node", f"Synthesizing pytest test suite for '{fp}'")
        return {"synthesized_tests": self.test_synthesizer.synthesize_tests(fp, legacy, modern), "status": "SYNTHESIZING_TESTS", "logs": state.get("logs", [])}

    def _collect_sandbox_deps(self, state: MigrationState, current_fp: str) -> Dict[str, str]:
        dep_files: Dict[str, str] = {}
        project_path = state.get("project_path", "")
        if project_path:
            for rel_file in state.get("files_to_migrate", []):
                if rel_file != current_fp and (Path(project_path) / rel_file).exists():
                    dep_files[rel_file] = (Path(project_path) / rel_file).read_text(encoding="utf-8")
        for comp in state.get("completed_files", []):
            dep_files[comp["file_path"]] = comp["migrated_code"]
        return dep_files

    def sandbox_execution_node(self, state: MigrationState) -> Dict[str, Any]:
        fp = state["current_file"]
        dep_files = self._collect_sandbox_deps(state, fp)

        self._log(state, "sandbox_execution_node", f"Executing sandbox checks for '{fp}'")
        res = self.sandbox.evaluate_code_and_tests(state.get("migrated_code") or "", fp, state.get("synthesized_tests") or "", dep_files)
        self._log(state, "sandbox_execution_node", f"Sandbox: {'PASSED' if res.success else 'FAILED'} ({res.tests_passed} passed, {res.tests_failed} failed)", "INFO" if res.success else "WARNING")
        return {"sandbox_results": res.model_dump(), "status": "SANDBOX_EVALUATED", "logs": state.get("logs", [])}

    def self_healer_node(self, state: MigrationState) -> Dict[str, Any]:
        fp = state["current_file"]
        cur = state.get("migrated_code") or ""
        sb = state.get("sandbox_results") or {}
        err = sb.get("error_summary") or sb.get("stderr") or "Unknown error"
        retries = state.get("retry_count", 0) + 1
        self._log(state, "self_healer_node", f"Self-healing '{fp}' (Attempt {retries}/{state.get('max_retries', 3)})", "WARNING")
        repaired = self.self_healer.repair(fp, cur, state.get("synthesized_tests") or "", err, retries, self._relevant_installed_packages(cur))
        return {"migrated_code": repaired, "retry_count": retries, "self_healing_feedback": err, "status": "SELF_HEALING", "logs": state.get("logs", [])}

    def human_review_node(self, state: MigrationState) -> Dict[str, Any]:
        fp = state["current_file"]
        sb = state.get("sandbox_results") or {}
        err = sb.get("error_summary") or sb.get("stderr") or "Exceeded retry limit"
        if self.checkpoint and fp:
            cnt = self.checkpoint.mark_failed(fp, err)
            self._log(state, "human_review_node", f"Persisted failure #{cnt} for '{fp}' in checkpoint.", "WARNING")
        self._log(state, "human_review_node", f"Human review requested for '{fp}'", "CAUTION")
        return {"human_approval_required": True, "status": "WAITING_APPROVAL", "logs": state.get("logs", [])}

    def module_completed_node(self, state: MigrationState) -> Dict[str, Any]:
        idx, files, fp = state.get("current_file_idx", 0), state.get("files_to_migrate", []), state["current_file"]
        legacy, modern, tests = state["source_code"], state.get("migrated_code") or "", state.get("synthesized_tests") or ""
        record = {
            "file_path": fp, "legacy_code": legacy, "migrated_code": modern, "synthesized_tests": tests,
            "diff": self.reviewer.compute_diff(fp, legacy, modern),
            "retries": state.get("retry_count", 0), "tests_passed": (state.get("sandbox_results") or {}).get("tests_passed", 0),
        }
        if self.checkpoint:
            self.checkpoint.mark_completed(record)
        completed = list(state.get("completed_files", [])) + [record]
        next_idx = idx + 1
        self._log(state, "module_completed_node", f"Module '{fp}' migrated! ({next_idx}/{len(files)})")

        updates: Dict[str, Any] = {
            "completed_files": completed, "current_file_idx": next_idx, "retry_count": 0,
            "human_approval_required": False, "status": "MODULE_COMPLETED", "logs": state.get("logs", []),
        }
        if next_idx < len(files):
            next_file = files[next_idx]
            full_path = Path(state["project_path"]) / next_file
            updates.update({
                "current_file": next_file,
                "source_code": full_path.read_text(encoding="utf-8") if full_path.exists() else "",
                "ast_analysis": CodeASTAnalyzer(state["project_path"]).analyze_file(full_path).model_dump() if full_path.exists() else {},
                "migrated_code": None, "synthesized_tests": None, "migration_plan": None, "sandbox_results": None,
            })
        return updates

    def pr_generator_node(self, state: MigrationState) -> Dict[str, Any]:
        completed = state.get("completed_files", [])
        total = max(len(state.get("dependency_graph") or {}), len(state.get("files_to_migrate", [])))
        final_status = "FAILED" if not completed else ("PARTIAL_FAILURE" if len(completed) < total else "COMPLETED")

        project_path = state.get("project_path", "")
        req_path = Path(project_path) / "requirements.txt" if project_path else None
        existing_req = req_path.read_text(encoding="utf-8") if req_path and req_path.exists() else ""
        target_versions = self.config.upgrade_profile.target_versions if self.config.upgrade_profile else None
        dep_changes = compute_dependency_changes(completed, existing_requirements_text=existing_req, target_versions=target_versions)
        if self.config.check_dep_conflicts:
            conflict_res = check_dependency_conflicts(dep_changes.get("updated_requirements", ""))
            dep_changes["conflict_check"] = conflict_res
            if not conflict_res.get("ok") and final_status == "COMPLETED":
                final_status = "PARTIAL_FAILURE"

        verify_note = ""
        if final_status == "COMPLETED" and self.config.test_cmd and completed:
            last, others = completed[-1], {c["file_path"]: c["migrated_code"] for c in completed[:-1]}
            v_res = self.sandbox.evaluate_code_and_tests(last["migrated_code"], last["file_path"], last.get("synthesized_tests") or "def test_noop(): pass\n", others)
            if not v_res.success:
                final_status = "PARTIAL_FAILURE"
                verify_note = f"\n\n### Final Whole-Repo Verification: FAILED\n```\n{v_res.error_summary or v_res.stderr}\n```\n"
            else:
                verify_note = f"\n\n### Final Whole-Repo Verification: PASSED ({v_res.tests_passed} tests)\n"

        self._log(state, "pr_generator_node", f"Generated PR summary for {len(completed)}/{total} files (status={final_status})", "INFO" if final_status == "COMPLETED" else "WARNING")
        pr_text = self.reviewer.generate_pr_summary(project_path, completed) + format_dependency_report(dep_changes) + verify_note
        return {"pr_summary": pr_text, "dependency_changes": dep_changes, "status": final_status, "logs": state.get("logs", [])}

    # --- Routers & Graph Assembly ---
    @staticmethod
    def route_after_ast_analyzer(state: MigrationState) -> Literal["architect_node", "pr_generator_node"]:
        return "pr_generator_node" if state.get("status") == "ALL_ALREADY_COMPLETED" else "architect_node"

    @staticmethod
    def route_after_sandbox(state: MigrationState) -> Literal["module_completed_node", "self_healer_node", "human_review_node"]:
        if (state.get("sandbox_results") or {}).get("success", False):
            return "module_completed_node"
        return "self_healer_node" if state.get("retry_count", 0) < state.get("max_retries", 3) else "human_review_node"

    @staticmethod
    def route_after_module_completed(state: MigrationState) -> Literal["architect_node", "pr_generator_node"]:
        return "architect_node" if state.get("current_file_idx", 0) < len(state.get("files_to_migrate", [])) else "pr_generator_node"

    @staticmethod
    def route_after_human_review(state: MigrationState) -> Literal["module_completed_node", "pr_generator_node"]:
        return "module_completed_node" if state.get("human_approved", False) else "pr_generator_node"

    def build(self, with_checkpointer: bool = True):
        wf = StateGraph(MigrationState)
        for name, fn in [
            ("ast_analyzer_node", self.ast_analyzer_node), ("architect_node", self.architect_node),
            ("transpiler_node", self.transpiler_node), ("test_synthesizer_node", self.test_synthesizer_node),
            ("sandbox_execution_node", self.sandbox_execution_node), ("self_healer_node", self.self_healer_node),
            ("human_review_node", self.human_review_node), ("module_completed_node", self.module_completed_node),
            ("pr_generator_node", self.pr_generator_node),
        ]:
            wf.add_node(name, fn)

        wf.add_edge(START, "ast_analyzer_node")
        wf.add_conditional_edges("ast_analyzer_node", self.route_after_ast_analyzer, {"architect_node": "architect_node", "pr_generator_node": "pr_generator_node"})
        wf.add_edge("architect_node", "transpiler_node")
        wf.add_edge("transpiler_node", "test_synthesizer_node")
        wf.add_edge("test_synthesizer_node", "sandbox_execution_node")
        wf.add_edge("self_healer_node", "sandbox_execution_node")
        wf.add_conditional_edges("sandbox_execution_node", self.route_after_sandbox, {"module_completed_node": "module_completed_node", "self_healer_node": "self_healer_node", "human_review_node": "human_review_node"})
        wf.add_conditional_edges("module_completed_node", self.route_after_module_completed, {"architect_node": "architect_node", "pr_generator_node": "pr_generator_node"})
        wf.add_conditional_edges("human_review_node", self.route_after_human_review, {"module_completed_node": "module_completed_node", "pr_generator_node": "pr_generator_node"})
        wf.add_edge("pr_generator_node", END)
        return wf.compile(checkpointer=MemorySaver() if with_checkpointer else None, interrupt_before=["human_review_node"] if with_checkpointer else [])
