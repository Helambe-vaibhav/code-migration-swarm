# `code-migration-swarm` — Engineering Evaluation, Issues & Resolutions Report

**Date:** December 29, 2026  
**Project:** [`code-migration-swarm`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm) (`RefactorSwarm`)  
**Reasoning Engine:** Google Antigravity CLI (`agy -p`) — local Ollama removed  
**Unit Test Suite:** `26 / 26` passing (`pytest -v tests/`)

---

## 1. End-to-End Process

1. **Codebase Audit & Cleanup**
   - Evaluated candidate projects in `ResumeProjects/`; removed unused early prototypes (`BabyNeuron`, `BackTest`).
   - Audited `code-migration-swarm` architecture (`ast_analyzer.py`, `graph.py`, `sandbox.py`, `llm_client.py`, 5 agents, FastAPI UI, CLI).
2. **Real-World Benchmark Suite Creation**
   - Built **golden characterization tests** ([`benchmarks/characterization_tests.py`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/characterization_tests.py)) that run the *exact same behavioral contracts* against **both** legacy (sync) and migrated (sync/async) code—eliminating the blind spot of LLM self-graded tests.
   - Added **4 benchmark repos** (`legacy_payment_service`, `legacy_inventory_service`, `legacy_order_pricing`, `legacy_task_scheduler`) plus a nested-package test repo (`legacy_analytics_pipeline`).
   - Built [`eval_benchmark.py`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/eval_benchmark.py) measuring compilation, import rate, characterization pass rate & delta, runtime latency (ms), type-hint %, async %, anti-patterns, cyclomatic complexity, LOC delta, retries, and wall-clock migration time.
3. **LLM Backend Migration (Ollama → `agy`)**
   - Tested local Ollama on the host GPU (`NVIDIA T400 4GB`) and hit hardware timeouts.
   - Replaced `OllamaClient` with `AgyClient` (`/home/user/.local/bin/agy -p ... --effort low`) across `llm_client.py`, `cli.py`, `server.py`, `static/index.html`, `eval_benchmark.py`, and `README.md`.
4. **Iterative Bug Fixing & Feature Hardening**
   - Added backward-compatibility contract enforcement + cross-module dependency context to `TranspilerAgent`.
   - Fixed silent early-abort status reporting (`COMPLETED` → `FAILED` / `PARTIAL_FAILURE`) in `graph.py`.
   - Added dynamic **environment-package grounding** (`importlib.metadata.distributions()`) to `TranspilerAgent` and `SelfHealerAgent`.
   - Added **package-aware AST dependency resolution** (dotted modules, relative imports, duplicate-stem safety) in `ast_analyzer.py`.
   - Added **Docker container sandboxing** (`--network=none`, `--read-only`, `--memory=256m`, `--cpus=1`, `--pids-limit=64`, read-only workspace mount) with explicit `sandbox_backend` reporting in `sandbox.py`.
   - Added AST-based **target-repo `requirements.txt` updater** + **version-pin bumping** + **`uv`/`pip` dry-run transitive conflict checker** in `dependency_updater.py`.
   - Added **library-agnostic JSON/YAML upgrade rules** (`renamed_import`, `renamed_call`, `renamed_keyword`, `deprecated_pattern`) in `upgrade_rules.py` (`--rules-file`).
   - Added **pure re-export `__init__.py` preservation** and **unmigrated sibling seeding for circular imports** in `graph.py`.
   - Fixed `sandbox.py` error extractor to preserve pytest `E   ` exception lines and `raise` context (up to 20 lines).
   - Added **persistent stop-and-resume checkpointing** (`checkpoint_store.py`, `--resume`, `--checkpoint`, `--max-failures-before-reset`) to avoid re-running completed files and force clean legacy re-migration after repeated failures.
   - Added **4 token-reduction optimizations** (~60–75% fewer tokens): direct-dependency AST signatures only, trimmed installed-package lists, `--use-repo-tests`, and `--skip-architect`.
   - Added **`DualEnvironmentManager`** (`env_manager.py`) creating isolated `legacy` and `target` virtual environments via `uv` (preferred) or stdlib `venv` with zero leakage from the orchestrator's `.venv`.
5. **Testing Against Real Open-Source GitHub Repositories & Dual-Environment Upgrades**
   - Cloned and tested against 5 real GitHub repositories using **each repo's own official test suite**:
     - [`hukkin/tomli`](https://github.com/hukkin/tomli) (18 official tests)
     - [`hukkin/tomli-w`](https://github.com/hukkin/tomli-w) (269 official tests)
     - [`jmespath/jmespath.py`](https://github.com/jmespath/jmespath.py) (991 official tests)
     - [`theskumar/python-dotenv`](https://github.com/theskumar/python-dotenv) (264 core official tests)
     - [`pallets/markupsafe`](https://github.com/pallets/markupsafe) (`2.0.0` vs latest HEAD tests)
   - Verified **2 real dual-environment version upgrades**:
     - `pydantic==1.10.21` → `pydantic==2.14.4` (isolated venvs)
     - `Python 3.9.23` → `Python 3.12.11` (isolated venvs, removed `distutils`)

---

## 2. Issues Faced & Exact Resolutions

| # | Issue / Failure Mode | Root Cause | Resolution |
|---:|---|---|---|
| 1 | Local Ollama `qwen2.5-coder:14b` timed out at `120s` in `architect_node` | Host has `NVIDIA T400 4GB`; 10 GB model ran `75% CPU / 25% GPU` | Switched backend to Google Antigravity CLI (`AgyClient`, `agy -p`), removing local Ollama completely. |
| 2 | Local Ollama `qwen3:4b` timed out at `240s` in `test_synthesizer_node` | Ollama ignored `"think": false` and emitted long `<think>...</think>` chains (~15 tok/s) | Stripped `</think>` tags during debugging, then replaced Ollama with `AgyClient`. |
| 3 | `MockClient` passed `100%` self-tests while failing **`0%`** of golden characterization tests | LLM synthesized both code and tests for hardcoded `ModernRecord` / `process_record`, dropping real APIs | Built fixed, human-written golden characterization tests ([`characterization_tests.py`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/characterization_tests.py)). |
| 4 | `legacy_inventory_service` v1 regressed to `2/7 (28.6%)` | `models.Product` became a Pydantic v2 `BaseModel` (kwargs-only `__init__`), while `service.py` still called it positionally | Updated `TranspilerAgent` to prefer `@dataclass` / preserve positional args, and passed already-migrated dependency code into `transpile()`. Result jumped to **`7/7 (100%)`**. |
| 5 | `legacy_order_pricing` v1 regressed to `2/6 (33.3%)` | `calculate_order_total()` changed return type from `dict` to non-subscriptable `OrderTotalResponse` | Enforced exact return-type preservation in `TranspilerAgent`. Result jumped to **`6/6 (100%)`**. |
| 6 | Aborted migrations falsely reported `status = "COMPLETED"` | `pr_generator_node` hardcoded `"COMPLETED"` even when `human_review_node` exited early with `0/3` files | Updated `pr_generator_node` to report `"FAILED"` (`0` files), `"PARTIAL_FAILURE"` (`< total`), or `"COMPLETED"` (`== total`). |
| 7 | `legacy_payment_service` v2 stopped on `database.py` (`PARTIAL_FAILURE`) | `database.py` used `sqlite3`; neither `aiosqlite` nor `asyncpg` was installed in `.venv` | Added dynamic `importlib.metadata.distributions()` grounding to `TranspilerAgent` & `SelfHealerAgent` (fall back to `asyncio.to_thread` when an async driver is absent) + saved `failure_diagnostics` in `eval_benchmark.py`. Result jumped to **`6/6 (100%)`**. |
| 8 | Cross-package filename collisions (`pkg_a/utils.py` vs `pkg_b/utils.py`) | `ast_analyzer.py` matched internal imports by bare file `stem` only | Implemented exact dotted-module, relative-import (`node.level`), and unambiguous stem resolution in `ast_analyzer.py`. |
| 9 | `discover_python_files()` returned `{}` (0 files) on `hukkin/tomli` | Checked hidden directories on full absolute path (`p.parts`), matching `~/.gemini/...` above `project_path` | Changed check to `p.relative_to(self.project_root).parts`. |
| 10 | Nested-package pytest imports failed (`utils` instead of `ingest.utils`) | `test_synthesizer.py` used `Path(file_path).stem`, and `sandbox.py` omitted parent `__init__.py` files | Switched `test_synthesizer.py` to dotted module paths and added `_ensure_package_inits()` in `sandbox.py`. |
| 11 | `hukkin/tomli` v1 stopped on `tomli/__init__.py` (`3/4 PARTIAL_FAILURE`) | Pipeline unnecessarily rewrote and synthesized full tests for an 8-line pure re-export `__init__.py` | Added `_is_pure_reexport_init()` guard in `graph.py` to preserve metadata/re-export `__init__.py` files with a smoke test. Result jumped to **`4/4 COMPLETED`** (`82s` faster). |
| 12 | `jmespath/jmespath.py` v1 stopped on `jmespath/__init__.py` (`4/8 PARTIAL_FAILURE`) | Circular import (`__init__.py` ↔ `parser.py` / `visitor.py`); cycle fallback ordered `__init__.py` before `parser.py`, so `parser.py` was absent from the sandbox | Updated `sandbox_execution_node` to seed unmigrated sibling `.py` files from `project_path` and overlay migrated modules on top. Result jumped to **`7/8`** (`__init__.py`, `functions.py`, `visitor.py` all passed; **`990/991`** official tests passed in `1.32s`). |
| 13 | No security isolation / no target dependency tracking | `sandbox.py` only used host `subprocess`; target `requirements.txt` was ignored | Added hardened Docker backend (`--network=none`, `--read-only`, resource limits, explicit `sandbox_backend` reporting), `dependency_updater.py` with version-pin bumping, `uv`/`pip` dry-run conflict checks (`--check-deps`), and `upgrade_rules.py` (`--rules-file`). |
| 14 | `SelfHealerAgent` missed custom exceptions on retry | `sandbox.py` filtered out pytest `E   ` exception lines and `raise` context | Updated `sandbox.py` to keep `E   ` lines, `raise `, and standard Python exception names (tail window `20` lines). `jmespath.py` v3 finished **`8/8 COMPLETED`** (`88s` faster). |
| 15 | High token usage & no stop/resume on token limits | Full bodies of all completed files + full pip list sent on every call; no disk state | Added `checkpoint_store.py` (`--resume`, forced legacy reset after repeated failures) and 4 token optimizations (direct-dep AST signatures only, trimmed installed-package list, `--use-repo-tests`, `--skip-architect`). |
| 16 | Legacy & target repos shared the orchestrator's `.venv` | `sandbox.py` assumed Python `3.12` and orchestrator packages | Built `DualEnvironmentManager` (`env_manager.py`) creating isolated `legacy_venv` and `target_venv` via `uv` / `venv`, wired into `ExecutionSandbox(python_bin=...)`, `SwarmGraphBuilder(target_env=...)`, and `cli.py` (`--legacy-python`, `--target-python`). |
| 17 | Subprocess sandbox leaked host env vars & lacked real repo test gate | `os.environ.copy()` passed secrets; no `--test-cmd` or whole-repo check | Added `_sanitized_env()`, `--test-cmd`, and final whole-repo verification pass in `pr_generator_node`. |
| 18 | Git tag creation returned `null` when global git config was unset | `git tag -a` requires `user.name` / `user.email` | Added `-c user.name=... -c user.email=...` to `git tag -a` in `git_manager.py`. |
| 19 | `OSError: [Errno 7] Argument list too long` on large files (`click/core.py`) | `AgyClient.invoke()` passed huge prompts on argv (`-p`) exceeding Linux 128 KB limit | Switched `AgyClient.invoke()` to pass prompts via `stdin` (`input=combined_prompt`) and added AST chunking in `chunker.py` (`>600` lines). |
| 20 | Resume mode falsely reported `"COMPLETED"` on `16/17` | `pr_generator_node` compared `len(completed_files)` against only pending `files_to_migrate` | Updated check to `max(len(dependency_graph), len(files_to_migrate))`. |
| 21 | `click` `test_light_imports` failed after migration | LLM hoisted lazy function-local `import importlib.metadata` to top level in `click/decorators.py` | Added rule to `TranspilerAgent.SYSTEM_PROMPT`: keep function-local (lazy) imports inside their original functions. |

---

## 3. Quantitative Evaluation Summary

### A. Before vs After Patch — Internal Benchmark Suite (`--provider agy`)

| Repo | Char Tests (v1 → Final) | Retries (v1 → Final) | Type Hints | Async % | Anti-Patterns (Legacy → Final) | Runtime ms (Legacy → Final) | Final Verdict |
|---|---:|---:|---:|---:|---:|---:|---|
| `legacy_payment_service` | `0/6` (0%) → **`6/6` (100%)** | 0 → **0** | **100%** | **38.5%** | 6 → **0** | 1325.6 → **1233.5** (-7%) | **IMPROVED** |
| `legacy_inventory_service` | `2/7` (28.6%) → **`7/7` (100%)** | 1 → **0** | **100%** | **42.9%** | 9 → **0** | 203.2 → 211.0 | **IMPROVED** |
| `legacy_order_pricing` | `2/6` (33.3%) → **`6/6` (100%)** | 1 → **0** | **100%** | **30.0%** | 9 → **0** | 121.9 → **94.9** (-22%) | **IMPROVED** |
| `legacy_task_scheduler` | *(new)* → **`6/6` (100%)** | **0** | **100%** | **69.2%** | 9 → **0** | 314.9 → 328.4 | **IMPROVED** |

- **Overall golden characterization lift:** `20.6%` (v1) → **`100.0%` (`25/25`)** (final)
- **Self-healing retries needed:** `2` (v1) → **`0`** (final)

### B. Real Open-Source GitHub Repositories

| Repo | Files Migrated | Swarm Status | Official Test Suite (Legacy → Migrated) | Artifact |
|---|---:|---|---|---|
| [`hukkin/tomli-w`](https://github.com/hukkin/tomli-w) | **`2 / 2`** | **`COMPLETED`** (`92.5s`) | `269 passed, 2 xfailed` (`0.39s`) → **`269 passed, 2 xfailed` (`0.34s`, exit `0`)** | [`eval_results_tomli_w_real.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_tomli_w_real.json) |
| [`hukkin/tomli`](https://github.com/hukkin/tomli) *(v2)* | **`4 / 4`** | **`COMPLETED`** (`256.5s`) | `17 passed, 1 skipped` (`0.073s`) → **`16 passed, 1 skipped, 1 failed` (`0.077s`, `94.1%`)** | [`eval_results_tomli_real_v2.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_tomli_real_v2.json) |
| [`jmespath/jmespath.py`](https://github.com/jmespath/jmespath.py) *(v1)* | `4 / 8` | `PARTIAL_FAILURE` (`321.2s`) | `991 passed, 1 skipped` (`1.38s`) → **`990 passed, 1 skipped, 1 failed` (`1.36s`, `99.9%`)** | [`eval_results_jmespath_real.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_jmespath_real.json) |
| [`jmespath/jmespath.py`](https://github.com/jmespath/jmespath.py) *(v2)* | `7 / 8` | `PARTIAL_FAILURE` (`692.6s`, circular-import fix) | `991 passed, 1 skipped` (`1.38s`) → `990 passed, 1 skipped, 1 failed` (`1.32s`, `99.9%`) | [`eval_results_jmespath_real_v2.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_jmespath_real_v2.json) |
| [`jmespath/jmespath.py`](https://github.com/jmespath/jmespath.py) *(v3)* | **`8 / 8`** | **`COMPLETED`** (`604.7s`, checkpoint + `E   ` error fix) | `991 passed, 1 skipped` (`1.38s`) → **`989 passed, 1 skipped, 2 failed` (`1.68s`, `99.8%`)** | [`eval_results_jmespath_real_v3.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_jmespath_real_v3.json) |
| [`theskumar/python-dotenv`](https://github.com/theskumar/python-dotenv) | `2 / 8` *(checkpointed)* | `PARTIAL_FAILURE` (`200.2s`, resumable at file 3) | `264 passed, 2 skipped` (`1.60s`) → **`264 passed, 2 skipped` (`1.90s`, `100.0%`, exit `0`)** | [`eval_results_python_dotenv_real.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_python_dotenv_real.json) |
| [`pallets/markupsafe`](https://github.com/pallets/markupsafe) *(`2.0.0` → latest)* | **`2 / 2`** | **`COMPLETED`** (`45.4s`, compact mode) | Legacy `2.0.0` vs latest: `39 errors` → Migrated (no rules): `39 errors` *(confirmed `--rules-file` is needed for breaking API renames)* | [`eval_results_markupsafe_legacy_to_latest.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_markupsafe_legacy_to_latest.json) |
| [`tartley/colorama`](https://github.com/tartley/colorama) | **`6 / 6`** | **`COMPLETED`** (`101.4s`, git branch + tag) | `38 passed, 14 skipped` (`0.18s`) → **`38 passed, 14 skipped` (`0.08s`, `exit 0`)** | [`eval_results_colorama_real.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_colorama_real.json) |
| [`astanin/python-tabulate`](https://github.com/astanin/python-tabulate) | **`3 / 3`** | **`COMPLETED`** (`120.0s`, git branch + tag, diffs) | `286 passed, 51 skipped` (`1.73s`, `32.88 MB`) → **`286 passed, 51 skipped` (`1.70s`, `32.87 MB`, `-924` net lines)** | [`eval_results_tabulate_real.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_tabulate_real.json) |
| [`keleshev/schema`](https://github.com/keleshev/schema) | **`1 / 1`** | **`COMPLETED`** (`46.7s`, git branch + tag, diffs) | `120 passed` (`0.92s`, `25.48 MB`) → **`120 passed` (`0.89s`, `26.80 MB`, `exit 0`)** | [`eval_results_schema_real.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_schema_real.json) |
| [`pytest-dev/iniconfig`](https://github.com/pytest-dev/iniconfig) `v1.1.1` *(Py3.9→3.12)* | **`1 / 1`** | **`COMPLETED`** (`34.6s`, dual-env) | Legacy test suite failed collection under `pytest 9` (`py.test` removed) | [`eval_results_iniconfig_39_to_312.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_iniconfig_39_to_312.json) |
| [`pallets/click`](https://github.com/pallets/click) `8.0.1` *(17 files, Py3.9→3.12)* | **`17 / 17`** | **`COMPLETED`** (`86.4s` resume, chunker + git tag) | Legacy Py3.9: `487 passed, 1 failed` (`2.70s`) → Migrated Py3.12 (`-W ignore`): **`486 passed, 21 skipped, 1 xfailed, 2 failed` (`1.24s`, `99.6%`)** | [`eval_results_click_801_py39_to_py312.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_click_801_py39_to_py312.json) |

### C. Dual-Environment Version Upgrade Verification (`DualEnvironmentManager`)

| Upgrade Test | Legacy Env → Target Env | Legacy in Target | Migrated in Target | Time | Artifact |
|---|---|---|---|---:|---|
| **Pydantic v1 → v2** | `pydantic==1.10.21` → `pydantic==2.14.4` (`3.12.11`) | `exit 1` (v1 deprecation error) | **`exit 0` (`ALL_CHAR_TESTS_PASSED`, zero v1 deprecations, `requirements.txt` bumped, `uv` conflict check `ok: true`)** | `24.2s` | [`eval_results_dual_env_pydantic.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_dual_env_pydantic.json) |
| **Python 3.9 → 3.12** | `Python 3.9.23` → `Python 3.12.11` | `exit 1` (`ModuleNotFoundError: distutils`) | **`exit 0` (`ALL_PY312_TESTS_PASSED`, stdlib-only, zero `distutils`)** | `26.2s` | [`eval_results_py39_to_py312.json`](file:///home/user/vaibhav/AutoResume_Filling/ResumeProjects/code-migration-swarm/benchmarks/eval_results_py39_to_py312.json) |

---

## 4. Key Files Modified / Added

- **Core engine:** `code_migration_swarm/llm_client.py`, `code_migration_swarm/ast_analyzer.py`, `code_migration_swarm/sandbox.py`, `code_migration_swarm/graph.py`, `code_migration_swarm/state.py`
- **Agents:** `code_migration_swarm/agents/transpiler.py`, `code_migration_swarm/agents/self_healer.py`, `code_migration_swarm/agents/test_synthesizer.py`
- **New modules:** `code_migration_swarm/dependency_updater.py`, `code_migration_swarm/upgrade_rules.py`, `code_migration_swarm/checkpoint_store.py`, `code_migration_swarm/env_manager.py`, `code_migration_swarm/git_manager.py`, `code_migration_swarm/chunker.py`
- **CLI / UI / Eval:** `cli.py`, `server.py`, `static/index.html`, `eval_benchmark.py` (with `tracemalloc` peak RAM + saved `diff_stats`/`diffs`), `benchmarks/characterization_tests.py`
- **Tests (`26` passing):** `tests/test_ast_analyzer.py`, `tests/test_sandbox.py`, `tests/test_dependency_updater.py`, `tests/test_upgrade_rules.py`, `tests/test_checkpoint_store.py`, `tests/test_token_optimizations.py`, `tests/test_env_manager.py`, `tests/test_chunker.py`, `tests/test_swarm_graph.py`
