# `code-migration-swarm` — Complete Architecture & Industry Overview

A clear, no-hype guide to **what this project actually does**, **how it runs**, **every component**, **pre-LLM analysis**, **alternatives**, and **what the real world uses**.

---

## 1. Clear View: What Is Happening in This Project?

`code-migration-swarm` (`RefactorSwarm`) is a **Python-to-Python modernization orchestrator** built on **LangGraph**.

You point it at a legacy Python repository (and optionally an upgrade-rules file, a real test command, Python version pair, and a target git branch). It:
1. **Analyzes** the codebase deterministically using Python's `ast` module.
2. **Orders** files from lowest-level dependencies (leaf modules) up to top-level services.
3. **Migrates** each file one by one (or in AST chunks if `> 600` lines) into cleaner, typed, Python 3.12+ / async-ready code.
4. **Tests** each migrated file in a sandbox (using either the repo's real test suite or synthesized tests) and **self-heals** failures in a bounded retry loop.
5. **Checks dependencies** (direct import diff, version-pin bumps, optional `uv`/`pip` dry-run transitive conflict check).
6. **Versions the output** onto a **new git branch + annotated tag**, leaving the original branch untouched.

---

## 2. How the Process Runs (Step-by-Step)

```mermaid
flowchart TD
    A["START (Target Repo)"] --> B["1. AST Analyzer\n(Discover files, resolve pkg/relative imports,\nbuild DAG, topological order)"]
    B --> C{"Checkpoint Resume?\n(Skip completed files)"}
    C -->|"All done"| J
    C -->|"Pending / failed file"| D{"Pure re-export __init__.py?\nor --skip-architect?"}
    D -->|"Normal file"| E["2. Architect Node\n(LLM migration plan)"]
    D -->|"Skipped / fast path"| F["3. Transpiler Node\n(Chunked if >600 lines;\nenv-grounded + dep signatures + upgrade rules)"]
    E --> F
    F --> G{"4. Test Step\n(--use-repo-tests or\nLLM Test Synthesizer)"}
    G --> H["5. Execution Sandbox\n(Docker if available, else sanitized subprocess\nin target_env; runs pytest or --test-cmd)"]
    H -->|"PASS"| I["6. Module Completed\n(Compute diff, save disk checkpoint)"]
    H -->|"FAIL & retries < max"| K["Self-Healer Node\n(Diagnose E-lines / traceback & repair)"]
    K --> H
    H -->|"FAIL & retries >= max"| L["Human Review Node\n(HITL interrupt / persist failure count)"]
    L -->|"Approved"| I
    L -->|"Stop"| J
    I -->|"More files"| D
    I -->|"All files done"| J["7. PR Generator Node\n(Dependency diff, uv/pip conflict check,\nfinal whole-repo verification pass)"]
    J --> M["8. Git Manager (optional)\n(New branch, commit, tag, MIGRATION_SUMMARY.md)"]
    M --> N["END"]
```

---

## 3. All Components & Their Roles

| Component | File | Role |
|---|---|---|
| **Graph Orchestrator** | `code_migration_swarm/graph.py` | Thin LangGraph `StateGraph` orchestrator (`330` lines, down from `729`) wiring 9 nodes, cyclic retries, 4 conditional routers, `MemorySaver` + HITL interrupts, and final whole-repo verification. |
| **Configuration** | `code_migration_swarm/config.py` | Single typed `SwarmConfig` dataclass consolidating all graph/runtime options (backward-compatible with kwargs). |
| **State Schema** | `code_migration_swarm/state.py` | `TypedDict` and Pydantic models shared across all graph nodes (`MigrationState`, `ASTAnalysisResult`, `SandboxExecutionResult`). |
| **AST Analyzer** | `code_migration_swarm/ast_analyzer.py` | Discovers `.py` files (relative to root), resolves dotted & relative imports without stem collisions, detects legacy anti-patterns, computes cyclomatic complexity, sorts topologically, extracts compact public signatures (`extract_public_signatures`), and detects pure re-export `__init__.py` files (`is_pure_reexport_init`). |
| **Large-File Chunker** | `code_migration_swarm/chunker.py` | Splits files `> 600` lines into `<= 350`-line AST blocks, runs `transpile_file_in_chunks()` with `ast.parse()` validation, and falls back per-chunk on failure. |
| **LLM Client** | `code_migration_swarm/llm_client.py` | Unified interface supporting **Google Antigravity CLI (`agy -p` via `stdin`)**, **OpenAI API**, and a deterministic **`MockClient`**. (Local Ollama was removed due to 4 GB VRAM timeouts.) |
| **5 Agents** | `code_migration_swarm/agents/` | `architect.py` (blueprint), `transpiler.py` (modernize while preserving contracts & lazy imports), `test_synthesizer.py` (dotted-path pytest generation), `self_healer.py` (closed-loop traceback repair), `reviewer.py` (unified diffs & PR summary). |
| **Execution Sandbox** | `code_migration_swarm/sandbox.py` | Compiles & tests migrated code in **hardened Docker** (`--network=none`, `--read-only`, memory/CPU/PID limits) or **sanitized subprocess** (strips `*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `AWS_*`, etc.), preserves pytest `E   ` exception lines, and runs `--test-cmd`. |
| **Dual Env Manager** | `code_migration_swarm/env_manager.py` | Creates isolated `legacy_venv` and `target_venv` (via `uv` or stdlib `venv`) so target Python/library versions never mix with the orchestrator's `.venv`, plus `discover_installed_packages()` and `filter_relevant_packages()`. |
| **Upgrade Rules Engine** | `code_migration_swarm/upgrade_rules.py` | Library-agnostic JSON/YAML rule loader (`renamed_import`, `renamed_call`, `renamed_keyword`, `deprecated_pattern`) for any Python package (Hugging Face, Pydantic, PyTorch, internal SDKs, etc.). |
| **Dependency Updater** | `code_migration_swarm/dependency_updater.py` | Diffs third-party imports before vs after migration, maps common import names to PyPI names, updates/comments `requirements.txt`, bumps `target_versions`, and runs dry-run transitive conflict checks (`uv pip compile` / `pip install --dry-run`). |
| **Checkpoint Store** | `code_migration_swarm/checkpoint_store.py` | Disk-persisted JSON checkpoint (`.migration_checkpoint.json`) saved after every file for stop/resume and forced clean reset from legacy after repeated failures. |
| **Git Manager** | `code_migration_swarm/git_manager.py` | Creates a dedicated branch, writes migrated files + `requirements.txt` + `MIGRATION_SUMMARY.md`, commits, and tags the new version without touching the original branch. |
| **CLI & Web UI** | `cli.py`, `server.py`, `static/` | Rich interactive CLI (`--rules-file`, `--check-deps`, `--resume`, `--skip-architect`, `--use-repo-tests`, `--test-cmd`, `--legacy-python`, `--target-python`, `--git-branch`, `--git-tag`) and a FastAPI monitoring dashboard. |
| **Evaluation Harness** | `eval_benchmark.py`, `benchmarks/` | Measures compile/import rate, golden characterization pass rate, latency (ms), peak RAM (`tracemalloc`), type-hint %, async %, anti-patterns, complexity, LOC delta, retries, and saves full unified diffs. |

---

## 4. Do We Do Any Data / Code Analysis Before Running the Model?

**Yes—several deterministic checks run *before* any LLM call:**
1. **File discovery** (skips hidden directories, `.venv`, `__pycache__`, `build`, `dist`).
2. **AST parsing** per file: classes, methods, functions, arguments, type-hint presence, async flags, cyclomatic complexity, imports, and call sites.
3. **Package-aware dependency graph & topological sort** (`graphlib.TopologicalSorter`, with cycle fallback).
4. **Legacy anti-pattern scanning** (`urllib2`, `requests`, `time.sleep`, raw SQL `%` interpolation, bare `except:`, missing type hints).
5. **Custom upgrade-rule scanning** (`upgrade_rules.py`): flags exact line numbers and matches before prompting the transpiler.
6. **Pure re-export `__init__.py` detection**: skips unnecessary LLM calls entirely.
7. **Installed environment package inspection** (`importlib.metadata` inside `target_env`), trimmed to only packages imported by the current file + common async targets.
8. **Direct-dependency AST signature extraction**: sends only compact class/function headers (no bodies) to avoid $O(N^2)$ prompt bloat.

**What we do *not* analyze before the model:**
- Dynamic runtime call graphs / profiling data (which functions are actually hot paths).
- Static type-checker diagnostics (`mypy` / `pyright`).
- Codebase-wide semantic embeddings / vector search / RAG.
- Test-coverage maps (which lines of legacy code are actually covered by existing tests).

---

## 5. Alternatives & Do We Run Them?

### Alternatives
| Category | Tools | Strengths | Weaknesses |
|---|---|---|---|
| **Deterministic Python codemods** | **`ruff`**, **`pyupgrade`**, **`libcst`**, **`bowler`**, **`2to3`** | Instant, 100% deterministic, zero token cost, safe AST/CST edits | Only handles well-defined syntactic rules; cannot redesign architecture or infer complex intent |
| **Enterprise rule-based migration** | **OpenRewrite**, **Semgrep Autofix** | Scales to thousands of repos, repeatable recipes, multi-language | Requires writing/maintaining recipes for each API change |
| **Cloud / Enterprise AI migration** | **Amazon Q Code Transformation**, **GitHub Copilot App Modernization**, **Google internal LLM migration pipelines** | Deep IDE/CI integration, large-scale Java/Python upgrade automation | Proprietary, paid, closed-source |
| **General coding agents** | **Claude Code**, **Cursor**, **Aider**, **Antigravity (`agy`)** | Flexible, handles messy multi-file context interactively | Not a structured repeatable batch pipeline unless wrapped |
| **This project (`code-migration-swarm`)** | **LangGraph + AST + Sandbox + Checkpoints** | Transparent, customizable, open Python pipeline with AST ordering, checkpoint/resume, dual-env verification, and git branching | Slower & more expensive than deterministic codemods; still Python-only; non-deterministic LLM edits require real tests |

### Do We Run Any Alternatives?
**No head-to-head comparison yet.**
- We **do** use deterministic standard tooling *inside* our pipeline (`ast`, `graphlib`, `py_compile`, `pytest`, `uv` / `pip`, `tracemalloc`, `git`).
- We have **not** benchmarked `code-migration-swarm` side-by-side against `pyupgrade`, `ruff --fix`, `libcst`, or `OpenRewrite` on the same repos to measure where the LLM adds value over deterministic tools.

---

## 6. What Is Actually Used in the Real World?

In production engineering teams, automated migrations almost always follow a **hybrid funnel**:
1. **Deterministic tools first (`ruff`, `pyupgrade`, `libcst`, `OpenRewrite`, `Semgrep`)** — handle **80–90%** of mechanical changes (typing syntax, import renames, formatting, deprecated keyword args) cheaply and safely at massive scale.
2. **LLMs / multi-agent workflows second** — reserved for the **hard 10–20%** that rules can't express (sync→async refactors, complex business-logic restructuring, adapting to breaking framework semantics).
3. **Hard CI gates before merge** — real repo test suites, `mypy`/`pyright`, `ruff`, lockfile conflict resolution (`uv` / `poetry`), container sandboxing (Docker / Firecracker / gVisor), and human code review on small PRs.

See [`MIGRATION_EVALUATION_REPORT.md`](MIGRATION_EVALUATION_REPORT.md) for our complete empirical evaluation tables and all 21 real issues found and resolved.

---

## 7. Refactor Status & Code Health

- **Active Python files:** `32` (**`0` unused imports**, zero dead modules, zero stale Ollama defaults).
- **Orchestrator size:** `graph.py` refactored from `729` → **`330` lines** (`-55%`).
- **Automated tests:** **`26 / 26` passing** (`pytest -v tests/`).
