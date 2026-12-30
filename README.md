# RefactorSwarm (`code-migration-swarm`)

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![LangGraph](https://img.shields.io/badge/LangGraph-StateGraph-purple.svg)](https://github.com/langchain-ai/langgraph)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-teal.svg)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/tests-30%20passing-brightgreen.svg)](tests/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A **hybrid deterministic-first, stateful multi-agent LangGraph workflow** for **Python-to-Python modernization**—combining `ruff` (`UP,FURB,SIM,F401`), package-aware AST dependency ordering, auto-extracted deprecation rules, isolated dual virtual environments, and a bounded LLM self-healing loop (escalating only files that actually fail in the target environment).

- **Full architecture & industry comparison:** [`PROJECT_OVERVIEW.md`](PROJECT_OVERVIEW.md)
- **Empirical benchmarks & all 21 resolved issues:** [`MIGRATION_EVALUATION_REPORT.md`](MIGRATION_EVALUATION_REPORT.md)

---

## Features

- **Package-aware AST dependency graph:** resolves dotted and relative imports without cross-package stem collisions, detects legacy anti-patterns (`urllib2`, `requests`, `time.sleep`, raw SQL `%`, bare `except:`, missing type hints), and sorts leaf-first via `graphlib.TopologicalSorter`.
- **Hybrid deterministic-first gate (`--deterministic-first`):** runs `ruff check --select UP,FURB,SIM,F401 --target-version py312 --fix` + upgrade-rule scan + target-env sandbox check first; clean files skip the LLM completely (**`0` transpiler tokens**), and only failing or rule-matched files escalate to `TranspilerAgent` + `SelfHealerAgent`.
- **Token-efficient compact mode:** sends only direct-dependency AST signatures (no bodies), trims the installed-package list, skips unnecessary pure re-export `__init__.py` rewrites, preserves lazy (function-local) imports, and supports `--skip-architect` + `--use-repo-tests`.
- **Auto rule generation:** `extract_rules_from_warnings()` turns `-W default` pytest warnings/errors into rules at zero tokens, and `generate_rules_from_changelog()` converts release notes / `CHANGELOG.md` into a validated `UpgradeProfile` JSON.
- **Large-file AST chunking:** automatically splits modules `> 600` lines into `<= 350`-line AST blocks (`chunker.py`) with per-chunk syntax validation and safe fallback.
- **Persistent stop & resume:** saves progress to `.migration_checkpoint.json` after every file (`--resume`) and forces a clean re-migration from legacy source after repeated failures.
- **Dual isolated virtual environments:** manages separate `legacy` and `target` venvs via `uv` or stdlib `venv` (`--legacy-python`, `--target-python`), preventing version/package leakage.
- **Library-agnostic upgrade rules:** pass any JSON or YAML `--rules-file` (`renamed_import`, `renamed_call`, `renamed_keyword`, `deprecated_pattern`) for any Python library (Hugging Face, Pydantic, PyTorch, internal SDKs, etc.).
- **Dependency diffing & conflict checking:** updates `requirements.txt`, bumps `target_versions`, and runs dry-run transitive resolution via `uv pip compile` / `pip install --dry-run` (`--check-deps`).
- **Safe git versioning:** saves migrated code, `requirements.txt`, and `MIGRATION_SUMMARY.md` onto a **new git branch + annotated tag**, leaving the original branch untouched.
- **Hardened sandbox:** runs in Docker (`--network=none`, `--read-only`, memory/CPU/PID limits) when available, or in a credential-stripped subprocess fallback (`sandbox_backend="subprocess"`).

---

## Verified Results Summary

| Suite | Files | Status | Test Result |
|---|---:|---|---|
| Internal unit tests (`pytest tests/`) | — | PASS | `30 / 30` passing |
| [`pytest-dev/pluggy`](https://github.com/pytest-dev/pluggy) *(hybrid gate)* | `13 / 13` | `COMPLETED` (`26.5s`, git tag) | `229 passed` (`100%`, `13/13` skipped LLM — `0` transpiler tokens) |
| Mixed repo *(Py3.9+pydantic v1 → Py3.12+v2)* | `4 / 4` | `COMPLETED` (`35.7s`, git tag) | `helpers.py` & `legacy_typing.py` skipped (`0` tokens, `ruff -1` line); `compat.py` escalated & fixed |
| 4 internal benchmarks (`payment`, `inventory`, `pricing`, `scheduler`) | `12 / 12` | `COMPLETED` | `25 / 25` (`100%`), `0` retries, `0` anti-patterns |
| [`hukkin/tomli-w`](https://github.com/hukkin/tomli-w) | `2 / 2` | `COMPLETED` (`33.7s` git) | `269 passed, 2 xfailed` (`100%`, `0.34s` vs `0.39s`) |
| [`hukkin/tomli`](https://github.com/hukkin/tomli) | `4 / 4` | `COMPLETED` (`256.5s`) | `16 passed, 1 skipped, 1 failed` (`94.1%`) |
| [`jmespath/jmespath.py`](https://github.com/jmespath/jmespath.py) | `8 / 8` | `COMPLETED` (`604.7s`) | `989 passed, 1 skipped, 2 failed` (`99.8%`, peak RAM `31.2 → 40.0 MB`) |
| [`theskumar/python-dotenv`](https://github.com/theskumar/python-dotenv) | `2 / 8` *(checkpointed)* | `PARTIAL_FAILURE` | `264 passed, 2 skipped` (`100%` core, peak RAM `43.3 → 43.3 MB`) |
| [`tartley/colorama`](https://github.com/tartley/colorama) | `6 / 6` | `COMPLETED` (`101.4s`, git tag) | `38 passed, 14 skipped` (`100%`, `0.08s` vs `0.18s`) |
| [`astanin/python-tabulate`](https://github.com/astanin/python-tabulate) | `3 / 3` | `COMPLETED` (`120.0s`, git tag) | `286 passed, 51 skipped` (`100%`, `-924` net lines, peak RAM `32.9 → 32.9 MB`) |
| [`keleshev/schema`](https://github.com/keleshev/schema) | `1 / 1` | `COMPLETED` (`46.7s`, git tag) | `120 passed` (`100%`, `0.89s` vs `0.92s`, peak RAM `25.5 → 26.8 MB`) |
| [`pytest-dev/iniconfig`](https://github.com/pytest-dev/iniconfig) `v1.1.1` *(Py3.9→3.12)* | `1 / 1` | `COMPLETED` (`34.6s`) | Legacy `pytest 9` `py.test` incompatibility in test file |
| [`pallets/click`](https://github.com/pallets/click) `8.0.1` *(17 files, Py3.9→3.12)* | `17 / 17` | `COMPLETED` (`86.4s` resume) | `486 passed, 21 skipped, 1 xfailed, 2 failed` (`1.24s` vs `2.70s`) |
| Dual-env: `pydantic 1.10.21 → 2.14.4` | `1 / 1` | `COMPLETED` (`24.2s`) | `exit 1 → exit 0` (zero v1 deprecations, `uv` conflict check OK) |
| Dual-env: `Python 3.9.23 → 3.12.11` | `1 / 1` | `COMPLETED` (`26.2s`) | `exit 1 → exit 0` (removed `distutils` replaced with stdlib) |

---

## Installation

**Prerequisites:** Python `3.10+`, `git`. Optional: [`uv`](https://github.com/astral-sh/uv) (faster venvs & conflict checking), `docker` (container isolation), [`agy`](https://antigravity.google) CLI (default zero-API-key provider).

```bash
git clone https://github.com/Helambe-vaibhav/code-migration-swarm.git
cd code-migration-swarm

uv venv .venv
source .venv/bin/activate
uv pip install -e .
```

---

## Usage

### 1. Basic Migration (CLI)

```bash
# Default provider: Google Antigravity CLI (`agy`)
python cli.py --target benchmarks/legacy_payment_service --provider agy

# Deterministic mock (instant offline demo / CI check)
python cli.py --target benchmarks/legacy_payment_service --provider mock

# OpenAI API
export OPENAI_API_KEY="sk-..."
python cli.py --target benchmarks/legacy_payment_service --provider openai --model gpt-4o-mini
```

### 2. Recommended Production-Style Run

Compact token-saving mode, real repo tests, dependency conflict check, isolated Python versions, checkpointing, and saving to a new git branch + tag:

```bash
python cli.py \
  --target /path/to/repo \
  --provider agy \
  --deterministic-first \
  --skip-architect \
  --use-repo-tests \
  --test-cmd "pytest -q tests" \
  --legacy-python 3.9 \
  --target-python 3.12 \
  --rules-file rules.json \
  --check-deps \
  --resume \
  --git-branch migration/py312 \
  --git-tag migrated-v1.0
```

### 3. CLI Flags Reference

| Flag | Default | Description |
|---|---|---|
| `--target`, `-t` | `benchmarks/legacy_payment_service` | Target Python repository directory |
| `--provider`, `-p` | `agy` | LLM provider: `agy`, `openai`, or `mock` |
| `--model`, `-m` | `None` | Optional model override |
| `--retries`, `-r` | `3` | Max self-healing retries per file |
| `--stack`, `-s` | `python_legacy_to_async_fastapi` | Target modernization stack label |
| `--rules-file` | `None` | JSON/YAML upgrade rules file for any Python library |
| `--check-deps` | `False` | Run dry-run transitive dependency conflict check (`uv`/`pip`) |
| `--checkpoint` | `<target>/.migration_checkpoint.json` | Custom checkpoint JSON path |
| `--resume` | `False` | Skip completed files; retry only failed/pending |
| `--max-failures-before-reset` | `2` | Force clean re-migration from legacy after N failures |
| `--skip-architect` | `False` | Skip LLM architect call (~25% fewer calls) |
| `--use-repo-tests` | `False` | Skip LLM test synthesis; use smoke test / repo tests |
| `--test-cmd` | `None` | Real test command to run inside sandbox & final check |
| `--legacy-python` | `None` | Isolated legacy Python version (e.g., `3.9`) |
| `--target-python` | `None` | Isolated target Python version (e.g., `3.12`) |
| `--git-branch` | `None` | Save migrated output to a new git branch & commit |
| `--git-tag` | `None` | Optional annotated git tag for the migrated commit |
| `--deterministic-first` | `False` | Run `ruff` + upgrade rules + target-env gate first; skip LLM on passing files |

### 4. Writing Custom Upgrade Rules (`rules.json`)

Works for **any** Python library (Hugging Face, Pydantic, PyTorch, Pandas, internal SDKs):

```json
{
  "name": "my_library_upgrade",
  "description": "Upgrade breaking APIs to target version",
  "target_versions": {
    "pydantic": ">=2.10.0",
    "transformers": ">=4.50.0"
  },
  "rules": [
    {
      "id": "pydantic_parse_obj",
      "kind": "renamed_call",
      "package": "pydantic",
      "old": "parse_obj",
      "new": "model_validate"
    },
    {
      "id": "hf_eval_strategy",
      "kind": "renamed_keyword",
      "package": "transformers",
      "old": "evaluation_strategy",
      "new": "eval_strategy"
    },
    {
      "id": "hf_adamw",
      "kind": "renamed_import",
      "package": "transformers",
      "old": "transformers.AdamW",
      "new": "torch.optim.AdamW"
    },
    {
      "id": "legacy_auth_token",
      "kind": "deprecated_pattern",
      "package": "generic",
      "old": "use_auth_token\\s*=",
      "new": "token="
    }
  ]
}
```

### 5. Interactive Web Dashboard

```bash
python server.py
```

Open `http://localhost:8000` to trigger migrations, inspect state transitions, review diffs, and approve HITL checkpoints.

### 6. Running Benchmarks

```bash
python eval_benchmark.py --provider agy --max-retries 2 --output benchmarks/eval_results.json
```

Saves compile/import rate, characterization pass rate, latency (ms), peak RAM (`tracemalloc`), type-hint %, async %, anti-patterns, complexity, retries, `diff_stats`, and full unified `diffs`.

---

## Project Structure

```text
code-migration-swarm/
├── cli.py                             # Rich interactive CLI
├── server.py                          # FastAPI web dashboard backend
├── eval_benchmark.py                  # Benchmark harness (equivalence, latency, RAM, diffs)
├── pyproject.toml                     # Package metadata & entry points
├── requirements.txt                   # Dependencies
├── PROJECT_OVERVIEW.md                # Detailed architecture & industry comparison
├── MIGRATION_EVALUATION_REPORT.md     # Full benchmark tables & 21 resolved issues
├── code_migration_swarm/
│   ├── config.py                      # SwarmConfig dataclass
│   ├── state.py                       # LangGraph TypedDict & Pydantic schemas
│   ├── graph.py                       # Thin LangGraph StateGraph orchestrator (330 lines)
│   ├── ast_analyzer.py                # AST discovery, pkg-aware DAG, signatures, init guard
│   ├── chunker.py                     # Large-file AST chunking (>600 lines)
│   ├── llm_client.py                  # agy CLI (stdin), OpenAI, and Mock clients
│   ├── sandbox.py                     # Docker / sanitized subprocess sandbox + E-line parser
│   ├── env_manager.py                 # DualEnvironmentManager (isolated legacy/target venvs)
│   ├── upgrade_rules.py               # Generic JSON/YAML upgrade rule scanner
│   ├── dependency_updater.py          # AST import diff, version bumps, uv/pip conflict check
│   ├── checkpoint_store.py            # Disk-persisted stop/resume & legacy reset
│   ├── git_manager.py                 # Branch, commit, and tag versioning
│   └── agents/
│       ├── architect.py               # Migration blueprint planner
│       ├── transpiler.py              # Backward-compatible modernizer (preserves lazy imports)
│       ├── test_synthesizer.py        # Dotted-path pytest generator
│       ├── self_healer.py             # Closed-loop diagnostic repair agent
│       └── reviewer.py                # Unified diff & PR summary generator
├── benchmarks/                        # 5 benchmark repos, golden tests & saved eval JSONs
├── static/                            # Web dashboard UI (HTML/CSS/JS)
└── tests/                             # 30 unit & integration tests
```

---

## Honest Limitations

- **Container isolation requires Docker on the host;** without Docker, execution falls back to subprocess mode (with credential env-var stripping, reported explicitly via `sandbox_backend="subprocess"`).
- **LLM-synthesized tests are not proof of equivalence;** always prefer `--test-cmd` with the target repo's real test suite or golden characterization tests.
- **Breaking library API upgrades require `--rules-file`** (generic modernization intentionally preserves legacy contracts).
- **Python only;** Git versioning (`--git-branch`, `--git-tag`) commits locally and does not open remote GitHub PRs automatically.
- **Single-call latency is mixed** (`async` targets I/O concurrency, not single-call CPU speed); `mypy`/`ruff` gates are not yet integrated inside the sandbox.

---

## Contributing

Contributions are welcome! Whether you're fixing bugs, adding deterministic codemod integrations (`ruff`/`libcst`/`mypy`), improving Docker sandboxing, or adding new benchmark repos:

1. **Fork & branch:**
   ```bash
   git checkout -b feat/your-change
   ```
2. **Keep modules focused:**
   - Avoid bloating `graph.py`—put domain helpers in their dedicated module (`ast_analyzer.py`, `sandbox.py`, `chunker.py`, `env_manager.py`, etc.).
   - Keep `SwarmConfig` as the single configuration object.
3. **Add unit tests** in `tests/` and verify the full suite passes with zero regressions:
   ```bash
   pytest -v tests/
   ```
4. **Keep evaluations honest:** if you change agent prompts or graph routing, run `eval_benchmark.py` (or a real repo test) and record real metrics—don't rely on `MockClient` self-tests alone.
5. **Open a Pull Request** describing what changed, why, and the test output.

---

## License

MIT License — see [LICENSE](LICENSE) for details.
