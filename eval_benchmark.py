"""
eval_benchmark.py
-----------------
Runs real LLM migrations via code-migration-swarm across multiple legacy
benchmark repositories and evaluates BEFORE (legacy) vs AFTER (migrated) on:
  - Compilation & import success
  - Golden characterization test equivalence (same tests on old vs new)
  - Runtime latency delta (ms)
  - AST quality delta (anti-patterns, type-hint coverage, async %, complexity, LOC)
  - Self-healing retries & wall-clock LLM migration time
"""

import argparse
import json
import py_compile
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).parent.resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from code_migration_swarm.ast_analyzer import CodeASTAnalyzer
from code_migration_swarm.graph import SwarmGraphBuilder
from code_migration_swarm.llm_client import get_llm_client
from code_migration_swarm.state import MigrationState
from benchmarks.characterization_tests import CHARACTERIZATION_RUNNERS


def compute_repo_ast_metrics(repo_dir: Path) -> Dict[str, Any]:
    analyzer = CodeASTAnalyzer(str(repo_dir))
    files = [f for f in analyzer.discover_python_files() if f.name != "__init__.py"]
    total_funcs = 0
    typed_funcs = 0
    async_funcs = 0
    total_antipatterns = 0
    total_complexity = 0
    total_loc = 0
    compile_ok = 0

    for f in files:
        content = f.read_text(encoding="utf-8")
        total_loc += len([l for l in content.splitlines() if l.strip()])
        try:
            py_compile.compile(str(f), doraise=True)
            compile_ok += 1
        except py_compile.PyCompileError:
            pass

        info = analyzer.analyze_file(f)
        total_antipatterns += len(info.deprecated_patterns)
        total_complexity += info.cyclomatic_complexity
        for fn in info.functions:
            total_funcs += 1
            if fn.has_type_hints:
                typed_funcs += 1
            if fn.is_async:
                async_funcs += 1

    n_files = len(files)
    return {
        "files": n_files,
        "compile_ok": compile_ok,
        "compile_rate_pct": round((compile_ok / n_files) * 100.0, 1) if n_files else 0.0,
        "loc": total_loc,
        "functions": total_funcs,
        "type_hint_pct": round((typed_funcs / total_funcs) * 100.0, 1) if total_funcs else 0.0,
        "async_pct": round((async_funcs / total_funcs) * 100.0, 1) if total_funcs else 0.0,
        "anti_patterns": total_antipatterns,
        "avg_complexity": round(total_complexity / n_files, 2) if n_files else 0.0,
    }


def classify_verdict(char_before: Dict[str, Any], char_after: Dict[str, Any], ast_before: Dict[str, Any], ast_after: Dict[str, Any]) -> str:
    if char_after["import_errors"] or ast_after["compile_rate_pct"] < 100.0:
        return "DEGRADED (import/compile failure)"
    pass_delta = char_after["pass_rate"] - char_before["pass_rate"]
    if pass_delta < -20.0:
        return "DEGRADED (major behavioral regression)"
    if pass_delta < 0.0:
        return "MIXED (minor behavioral regression)"
    if ast_after["anti_patterns"] < ast_before["anti_patterns"] and ast_after["type_hint_pct"] > ast_before["type_hint_pct"]:
        return "IMPROVED (equivalence preserved + quality up)"
    return "NEUTRAL (equivalence preserved)"


def run_repo_eval(repo_name: str, repo_dir: Path, provider: str, model: str, max_retries: int, timeout: int) -> Dict[str, Any]:
    print(f"\n=== Evaluating {repo_name} ({provider}:{model}) ===", flush=True)
    runner = CHARACTERIZATION_RUNNERS[repo_name]

    # 1. Baseline (Legacy)
    ast_before = compute_repo_ast_metrics(repo_dir)
    char_before = runner(repo_dir)
    print(
        f"  [Legacy]  char={char_before['passed']}/{char_before['total']} ({char_before['pass_rate']}%), "
        f"runtime={char_before['runtime_ms']}ms, hints={ast_before['type_hint_pct']}%, "
        f"async={ast_before['async_pct']}%, antipatterns={ast_before['anti_patterns']}",
        flush=True,
    )

    # 2. Run Swarm Migration with real LLM on a temp copy of non-empty modules
    llm = get_llm_client(provider=provider, model=model)
    builder = SwarmGraphBuilder(llm=llm, timeout_seconds=timeout)
    graph = builder.build(with_checkpointer=False)

    with tempfile.TemporaryDirectory(prefix=f"src_{repo_name}_") as src_td:
        src_copy = Path(src_td)
        for f in repo_dir.glob("*.py"):
            if f.name == "__init__.py" and not f.read_text(encoding="utf-8").strip():
                continue
            (src_copy / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")

        initial_state: MigrationState = {
            "project_path": str(src_copy),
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
            "max_retries": max_retries,
            "self_healing_feedback": None,
            "human_approval_required": False,
            "human_approved": False,
            "human_comments": None,
            "completed_files": [],
            "pr_summary": None,
            "status": "INITIALIZED",
            "logs": [],
        }

        t0 = time.perf_counter()
        final_state = graph.invoke(initial_state)
        migration_time_s = round(time.perf_counter() - t0, 2)

    completed = final_state.get("completed_files", [])
    total_retries = sum(int(f.get("retries", 0)) for f in completed)
    llm_self_tests_passed = sum(int(f.get("tests_passed", 0)) for f in completed)

    # 3. Write migrated files to isolated temp dir and run Golden Characterization Tests
    with tempfile.TemporaryDirectory(prefix=f"eval_{repo_name}_") as td:
        mig_dir = Path(td)
        (mig_dir / "__init__.py").write_text("", encoding="utf-8")
        for f in completed:
            target = mig_dir / f["file_path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f["migrated_code"], encoding="utf-8")

        ast_after = compute_repo_ast_metrics(mig_dir)
        char_after = runner(mig_dir)

    verdict = classify_verdict(char_before, char_after, ast_before, ast_after)
    print(
        f"  [Migrated] char={char_after['passed']}/{char_after['total']} ({char_after['pass_rate']}%), "
        f"runtime={char_after['runtime_ms']}ms, hints={ast_after['type_hint_pct']}%, "
        f"async={ast_after['async_pct']}%, antipatterns={ast_after['anti_patterns']}, "
        f"retries={total_retries}, time={migration_time_s}s -> {verdict}",
        flush=True,
    )
    if char_after["import_errors"]:
        print(f"  [Import Errors] {char_after['import_errors']}", flush=True)
    for d in char_after["details"]:
        if d["status"] == "FAIL":
            print(f"  [Char FAIL] {d['case']}: {d['error']}", flush=True)

    file_diffs = {f["file_path"]: f.get("diff", "") for f in completed}
    file_diff_stats = {
        f["file_path"]: {
            "added": sum(1 for l in f.get("diff", "").splitlines() if l.startswith("+") and not l.startswith("+++")),
            "removed": sum(1 for l in f.get("diff", "").splitlines() if l.startswith("-") and not l.startswith("---")),
        }
        for f in completed
    }

    return {
        "repo": repo_name,
        "provider": provider,
        "model": model,
        "final_status": final_state.get("status"),
        "migration_time_s": migration_time_s,
        "expected_files": len([f for f in final_state.get("files_to_migrate", []) if not f.endswith("__init__.py")]),
        "files_migrated": len(completed),
        "total_retries": total_retries,
        "llm_synthesized_tests_passed": llm_self_tests_passed,
        "diff_stats": file_diff_stats,
        "diffs": file_diffs,
        "legacy_ast": ast_before,
        "migrated_ast": ast_after,
        "legacy_char": char_before,
        "migrated_char": char_after,
        "failure_diagnostics": (
            {
                "failed_module": final_state.get("current_file"),
                "sandbox_results": final_state.get("sandbox_results"),
                "last_logs": (final_state.get("logs") or [])[-12:],
            }
            if final_state.get("status") != "COMPLETED"
            else None
        ),
        "deltas": {
            "char_pass_rate_delta": round(char_after["pass_rate"] - char_before["pass_rate"], 2),
            "runtime_ms_delta": round(char_after["runtime_ms"] - char_before["runtime_ms"], 2),
            "peak_ram_kb_delta": round(char_after.get("peak_ram_kb", 0.0) - char_before.get("peak_ram_kb", 0.0), 2),
            "type_hint_pct_delta": round(ast_after["type_hint_pct"] - ast_before["type_hint_pct"], 1),
            "async_pct_delta": round(ast_after["async_pct"] - ast_before["async_pct"], 1),
            "antipatterns_delta": ast_after["anti_patterns"] - ast_before["anti_patterns"],
            "complexity_delta": round(ast_after["avg_complexity"] - ast_before["avg_complexity"], 2),
            "loc_delta": ast_after["loc"] - ast_before["loc"],
        },
        "verdict": verdict,
    }


def main():
    parser = argparse.ArgumentParser(description="Evaluate code-migration-swarm with real LLM + characterization tests.")
    parser.add_argument("--provider", default="agy", help="LLM provider (agy, openai, mock)")
    parser.add_argument("--model", default=None, help="Optional model name (leave unset for agy default)")
    parser.add_argument("--max-retries", type=int, default=2, help="Max self-healing retries per module")
    parser.add_argument("--timeout", type=int, default=20, help="Sandbox pytest timeout (seconds)")
    parser.add_argument("--repos", nargs="*", default=list(CHARACTERIZATION_RUNNERS.keys()))
    parser.add_argument("--output", default="benchmarks/eval_results.json", help="Output JSON report path")
    args = parser.parse_args()

    results = []
    for repo_name in args.repos:
        repo_dir = ROOT / "benchmarks" / repo_name
        results.append(run_repo_eval(repo_name, repo_dir, args.provider, args.model, args.max_retries, args.timeout))

    report = {
        "timestamp": datetime.now().isoformat(),
        "provider": args.provider,
        "model": args.model,
        "max_retries": args.max_retries,
        "results": results,
    }

    out_path = ROOT / args.output
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved full evaluation report to {out_path}", flush=True)


if __name__ == "__main__":
    main()
