# RefactorSwarm: Autonomous Enterprise Code Migration & Test-Driven Refactoring Swarm

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.2+-purple.svg)](https://github.com/langchain-ai/langgraph)
[![LangChain](https://img.shields.io/badge/LangChain-1.4+-green.svg)](https://github.com/langchain-ai/langchain)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-teal.svg)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

An experimental, cyclic multi-agent system built with **LangGraph** and **LangChain** for Python code modernization, package-aware AST dependency sequencing, test-driven self-healing, persistent checkpoint/resume, and dual-environment verification.

> **See [`MIGRATION_EVALUATION_REPORT.md`](MIGRATION_EVALUATION_REPORT.md)** for full benchmark numbers, all 21 real issues found & fixed, peak-RAM measurements, and real open-source GitHub repo evaluations.

## Verified Results Summary

| Suite | Files Migrated | Status | Test Result |
|---|---:|---|---|
| Internal unit tests (`pytest tests/`) | — | PASS | `26/26` passing |
| 4 internal benchmark repos (`payment`, `inventory`, `pricing`, `scheduler`) | `12/12` | `COMPLETED` | `25/25` (`100%`), `0` retries, `100%` type hints, `0` anti-patterns |
| [`hukkin/tomli-w`](https://github.com/hukkin/tomli-w) | `2/2` | `COMPLETED` (`33.7s` git) | `269 passed, 2 xfailed` (`100%`, `0.34s` vs `0.39s`) |
| [`hukkin/tomli`](https://github.com/hukkin/tomli) | `4/4` | `COMPLETED` (`256.5s`) | `16 passed, 1 skipped, 1 failed` (`94.1%`) |
| [`jmespath/jmespath.py`](https://github.com/jmespath/jmespath.py) | `8/8` | `COMPLETED` (`604.7s`) | `989 passed, 1 skipped, 2 failed` (`99.8%`, peak RAM `31.2 → 40.0 MB`) |
| [`theskumar/python-dotenv`](https://github.com/theskumar/python-dotenv) | `2/8` *(checkpointed)* | `PARTIAL_FAILURE` | `264 passed, 2 skipped` (`100%` core, peak RAM `43.3 → 43.3 MB`) |
| [`tartley/colorama`](https://github.com/tartley/colorama) | `6/6` | `COMPLETED` (`101.4s`, git tag) | `38 passed, 14 skipped` (`100%`, `0.08s` vs `0.18s`) |
| [`astanin/python-tabulate`](https://github.com/astanin/python-tabulate) | `3/3` | `COMPLETED` (`120.0s`, git tag) | `286 passed, 51 skipped` (`100%`, `-924` net lines, peak RAM `32.9 → 32.9 MB`) |
| [`keleshev/schema`](https://github.com/keleshev/schema) | `1/1` | `COMPLETED` (`46.7s`, git tag) | `120 passed` (`100%`, `0.89s` vs `0.92s`, peak RAM `25.5 → 26.8 MB`) |
| [`pytest-dev/iniconfig`](https://github.com/pytest-dev/iniconfig) `v1.1.1` *(Py3.9→3.12)* | `1/1` | `COMPLETED` (`34.6s`) | Legacy `pytest 9` `py.test` incompatibility in test file |
| [`pallets/click`](https://github.com/pallets/click) `8.0.1` *(17 files, Py3.9→3.12)* | `17/17` | `COMPLETED` (`86.4s` resume) | `486 passed, 21 skipped, 1 xfailed, 2 failed` (`1.24s` vs `2.70s`) |
| Dual-env: `pydantic 1.10.21 → 2.14.4` | `1/1` | `COMPLETED` (`24.2s`) | `exit 1 → exit 0` (zero v1 deprecations, `uv` conflict check OK) |
| Dual-env: `Python 3.9.23 → 3.12.11` | `1/1` | `COMPLETED` (`26.2s`) | `exit 1 → exit 0` (removed `distutils` replaced with stdlib) |

## Honest Limitations

- **Container isolation requires Docker on the host;** without Docker, execution falls back to subprocess mode (with secret env-var stripping, reported explicitly via `sandbox_backend="subprocess"`).
- **LLM-synthesized tests are not proof of equivalence;** always prefer `--test-cmd` with the target repo's real test suite or golden characterization tests.
- **Breaking library API upgrades require `--rules-file`** (generic modernization intentionally preserves legacy contracts).
- **Python only;** Git versioning (`--git-branch`, `--git-tag`) commits locally (does not open remote GitHub PRs automatically).

---

## 🏛️ System Architecture

`RefactorSwarm` models codebase modernization as a stateful, cyclic directed graph using LangGraph's `StateGraph`:

```
                             [ START ]
                                 │
                                 ▼
                     ┌───────────────────────┐
                     │   AST Analyzer Node   │  ──> Builds Dependency DAG & Topological Order
                     └───────────┬───────────┘
                                 │
                                 ▼
                     ┌───────────────────────┐
                     │    Architect Node     │  ──> Analyzes Invariants & Designs Migration Plan
                     └───────────┬───────────┘
                                 │
                                 ▼
                     ┌───────────────────────┐
                     │    Transpiler Node    │  ──> Emits Async / Typed Modern Code (Pydantic v2)
                     └───────────┬───────────┘
                                 │
                                 ▼
                     ┌───────────────────────┐
                     │ Test Synthesizer Node │  ──> Synthesizes Strict Pytest TDD Suites
                     └───────────┬───────────┘
                                 │
                                 ▼
                     ┌───────────────────────┐
           ┌───────> │  Execution Sandbox    │  ──> Compiles & Runs Pytest Subprocess
           │         └───────────┬───────────┘
           │                     │
   (Tests Failed &               ├──[ Passed ]───────────────────────┐
    Retries < Max)               │                                   │
           │                     ▼                                   │
┌──────────┴────────┐   ┌─────────────────┐                          │
│ Self-Healer Node  │   │   Human Review  │ (Retries Exceeded        │
│ (Cyclic Repair)   │   │   Node (HITL)   │  or Breaking Contract)   │
└───────────────────┘   └────────┬────────┘                          │
                                 │                                   │
                                 ├──[ Approved ]─────────────────────┤
                                 │                                   │
                                 ▼                                   ▼
                     ┌───────────────────────┐           ┌───────────────────────┐
                     │     Module Finish     │ ──(More)─>│ Next Module in Topo   │
                     └───────────┬───────────┘           └───────────────────────┘
                                 │ (All Done)
                                 ▼
                     ┌───────────────────────┐
                     │   PR Generator Node   │  ──> Computes Diffs & Generates Executive PR
                     └───────────┬───────────┘
                                 │
                                 ▼
                              [ END ]
```

---

## ⚡ Key Engineering Features

1. **Topological AST Dependency Ordering:**
   - Employs native Python `ast` parsing to discover module hierarchies, internal imports, and legacy anti-patterns (`requests`, `time.sleep`, string-formatted SQL, bare excepts, missing types).
   - Resolves dependencies using `graphlib.TopologicalSorter` so leaf dependencies (models, utility schemas) are modernized and verified before dependent business services.

2. **Test-Driven Synthesis & Isolated Sandbox Execution:**
   - Synthesizes rigorous `pytest` suites using `@pytest.mark.asyncio`, covering valid paths, boundary edge cases, and schema validation.
   - Executes code in isolated temporary workspaces with dedicated `PYTHONPATH` sandboxes, capturing `exit_code`, stdout, stderr, and actionable tracebacks.

3. **Closed-Loop Self-Healing Feedback Cycle:**
   - If tests or compilation fails, LangGraph routes state to the `SelfHealerAgent`.
   - The healer diagnoses root causes (unhandled coroutines, missing imports, signature discrepancies) and iteratively repairs code within a bounded retry loop.

4. **Human-in-the-Loop (HITL) Checkpoints:**
   - Features configurable interruption thresholds (`interrupt_before=["human_review_node"]`) and state persistence with `MemorySaver`.
   - Engineers can inspect diffs and approve or abort before state changes are committed.

5. **Multi-Provider LLM Flexibility:**
   - **Google Antigravity CLI (`agy`)**: Zero local GPU/Ollama requirements, zero external paid API keys.
   - **Cloud Providers**: OpenAI (`gpt-4o-mini`, `gpt-4o`), Anthropic, Google Gemini.
   - **Deterministic Mock Provider**: Lightning-fast offline verification and automated CI/CD runs.

---

## 📦 Project Structure

```
code-migration-swarm/
├── cli.py                             # Rich-powered interactive CLI
├── server.py                          # FastAPI web backend with REST endpoints
├── pyproject.toml                     # Package specification and scripts
├── requirements.txt                   # Production dependencies
├── code_migration_swarm/
│   ├── __init__.py
│   ├── state.py                       # TypedDict & Pydantic state schemas
│   ├── ast_analyzer.py                # AST static analysis & topological sorter
│   ├── llm_client.py                  # Multi-provider client (agy CLI, OpenAI, Mock)
│   ├── sandbox.py                     # Subprocess compiler & pytest sandbox
│   ├── graph.py                       # LangGraph StateGraph orchestration
│   └── agents/
│       ├── __init__.py
│       ├── architect.py               # Blueprint & contract invariance planner
│       ├── transpiler.py              # Code modernizer & async/type converter
│       ├── test_synthesizer.py        # Pytest test suite generator
│       ├── self_healer.py             # Closed-loop diagnostic repair agent
│       └── reviewer.py                # Diff generator & PR description writer
├── benchmarks/
│   └── legacy_payment_service/        # Authentic legacy sample codebase
│       ├── models.py                  # Untyped Python 3.6 legacy classes
│       ├── database.py                # Synchronous blocking SQLite layer
│       └── service.py                 # Synchronous business logic
├── static/
│   ├── index.html                     # Modern glassmorphism dashboard UI
│   ├── style.css                      # Design system with glowing active nodes
│   └── app.js                         # Real-time state polling & diff viewer
└── tests/
    ├── test_ast_analyzer.py           # AST discovery and topological sorting tests
    ├── test_sandbox.py                # Execution sandbox unit tests
    └── test_swarm_graph.py            # End-to-end StateGraph integration tests
```

---

## 🚀 Quickstart Guide

### 1. Installation

```bash
# Clone the repository
git clone https://github.com/Helambe-vaibhav/code-migration-swarm.git
cd code-migration-swarm

# Create virtual environment and install dependencies
uv venv .venv
source .venv/bin/activate
uv pip install -e .
```

### 2. Run Autonomous Migration via CLI

```bash
# Run with Google Antigravity CLI (agy)
python cli.py --target benchmarks/legacy_payment_service --provider agy

# Run with Deterministic Mock (Instant demo / CI/CD)
python cli.py --target benchmarks/legacy_payment_service --provider mock

# Run with OpenAI
export OPENAI_API_KEY="sk-..."
python cli.py --target benchmarks/legacy_payment_service --provider openai --model gpt-4o-mini
```

### 3. Launch Interactive Web Dashboard

```bash
# Start FastAPI server
python server.py
```
Open **`http://localhost:8000`** in your browser to monitor real-time agent execution, view glowing DAG state transitions, inspect live unified diffs, and authorize human-in-the-loop approvals.

---

## 🧪 Running Automated Tests

```bash
pytest -v tests/
```
All 7 unit and integration tests validate the AST parser, sandbox compiler, and full LangGraph state machine.

---

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
