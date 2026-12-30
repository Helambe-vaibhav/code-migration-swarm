#!/usr/bin/env python3
"""
cli.py
------
Rich-powered command-line interface for the Autonomous Code Migration Swarm.
"""

import sys
import argparse
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.syntax import Syntax
from rich.prompt import Confirm

from code_migration_swarm.llm_client import get_llm_client
from code_migration_swarm.graph import SwarmGraphBuilder
from code_migration_swarm.state import MigrationState
from code_migration_swarm.upgrade_rules import load_upgrade_profile
from code_migration_swarm.env_manager import DualEnvironmentManager
from code_migration_swarm.git_manager import save_migration_to_git


console = Console()


def print_banner():
    banner = """
[bold cyan]  ██████╗ ███████╗███████╗ █████╗  ██████╗████████╗ ██████╗ ██████╗ 
  ██╔══██╗██╔════╝██╔════╝██╔══██╗██╔════╝╚══██╔══╝██╔═══██╗██╔══██╗
  ██████╔╝█████╗  █████╗  ███████║██║        ██║   ██║   ██║██████╔╝
  ██╔══██╗██╔══╝  ██╔══╝  ██╔══██║██║        ██║   ██║   ██║██╔══██╗
  ██║  ██║███████╗██║     ██║  ██║╚██████╗   ██║   ╚██████╔╝██║  ██║
  ╚═╝  ╚═╝╚══════╝╚═╝     ╚═╝  ╚═╝ ╚═════╝   ╚═╝    ╚═════╝ ╚═╝  ╚═╝[/bold cyan]
[dim]  Autonomous Enterprise Code Migration & Test-Driven Refactoring Swarm (LangGraph)[/dim]
    """
    console.print(banner)


def run_cli():
    parser = argparse.ArgumentParser(description="Autonomous Enterprise Code Migration Swarm")
    parser.add_argument("--target", "-t", type=str, default="benchmarks/legacy_payment_service", help="Target project directory to migrate")
    parser.add_argument("--provider", "-p", type=str, default="agy", choices=["agy", "openai", "mock"], help="LLM Provider")
    parser.add_argument("--model", "-m", type=str, default=None, help="Optional model name")
    parser.add_argument("--retries", "-r", type=int, default=3, help="Max self-healing retries before human-in-the-loop")
    parser.add_argument("--stack", "-s", type=str, default="python_legacy_to_async_fastapi", help="Target architecture stack")
    parser.add_argument("--rules-file", type=str, default=None, help="Optional JSON/YAML upgrade rules file for any Python library")
    parser.add_argument("--check-deps", action="store_true", help="Run dry-run transitive dependency conflict check (uv/pip)")
    parser.add_argument("--checkpoint", type=str, default=None, help="Path to persistent migration checkpoint JSON file")
    parser.add_argument("--resume", action="store_true", help="Resume from checkpoint, skipping completed files and retrying only failed/pending")
    parser.add_argument("--max-failures-before-reset", type=int, default=2, help="Force clean re-migration from legacy source after N failures on a file")
    parser.add_argument("--skip-architect", action="store_true", help="Skip LLM architect node to save ~25% of LLM calls")
    parser.add_argument("--use-repo-tests", action="store_true", help="Skip LLM test synthesis and use lightweight import smoke test (use repo's own pytest suite)")
    parser.add_argument("--test-cmd", type=str, default=None, help="Real repo test command to run inside the sandbox (e.g. 'pytest -q tests')")
    parser.add_argument("--legacy-python", type=str, default=None, help="Optional isolated Python version for legacy baseline env (e.g. '3.9')")
    parser.add_argument("--target-python", type=str, default=None, help="Optional isolated Python version for target migrated env (e.g. '3.12')")
    parser.add_argument("--git-branch", type=str, default=None, help="Save migrated code onto a new git branch and commit it")
    parser.add_argument("--git-tag", type=str, default=None, help="Optional git tag name for the migrated version")
    parser.add_argument("--deterministic-first", action="store_true", help="Run ruff + target-env check first and skip LLM on files that already pass (0 tokens)")
    args = parser.parse_args()

    print_banner()

    target_dir = Path(args.target).resolve()
    if not target_dir.exists():
        console.print(f"[bold red]Error:[/bold red] Target directory '{target_dir}' does not exist.")
        sys.exit(1)

    console.print(Panel(
        f"[bold green]Target Project:[/bold green] {target_dir}\n"
        f"[bold green]LLM Provider:[/bold green] {args.provider.upper()} ({args.model})\n"
        f"[bold green]Architecture:[/bold green] {args.stack}\n"
        f"[bold green]Max Retries:[/bold green] {args.retries}",
        title="[bold yellow]Swarm Configuration[/bold yellow]",
        border_style="cyan"
    ))

    # Initialize LLM, optional DualEnvironmentManager & Graph
    dual_mgr = None
    target_env = None
    if args.legacy_python or args.target_python:
        dual_mgr = DualEnvironmentManager(
            legacy_python=args.legacy_python,
            target_python=args.target_python,
        )
        dual_mgr.setup(install_test_runner=True)
        target_env = dual_mgr.target_env

    with console.status("[bold green]Initializing Multi-Agent LangGraph Swarm...[/bold green]", spinner="dots"):
        llm = get_llm_client(provider=args.provider, model=args.model)
        upgrade_profile = load_upgrade_profile(args.rules_file) if args.rules_file else None
        ckpt_path = args.checkpoint or str(target_dir / ".migration_checkpoint.json")
        builder = SwarmGraphBuilder(
            llm=llm,
            upgrade_profile=upgrade_profile,
            check_dep_conflicts=args.check_deps,
            checkpoint_path=ckpt_path,
            resume=args.resume,
            max_file_failures_before_reset=args.max_failures_before_reset,
            skip_architect=args.skip_architect,
            use_repo_tests=args.use_repo_tests,
            target_env=target_env,
            test_cmd=args.test_cmd,
            deterministic_first=args.deterministic_first,
        )
        graph = builder.build(with_checkpointer=True)

    initial_state: MigrationState = {
        "project_path": str(target_dir),
        "target_stack": args.stack,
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
        "max_retries": args.retries,
        "self_healing_feedback": None,
        "human_approval_required": False,
        "human_approved": False,
        "human_comments": None,
        "completed_files": [],
        "pr_summary": None,
        "status": "INITIALIZED",
        "logs": []
    }

    config = {"configurable": {"thread_id": "cli_migration_session_001"}}
    console.print("\n[bold cyan]🚀 Starting Autonomous Migration Swarm Loop...[/bold cyan]\n")

    current_state = initial_state
    for event in graph.stream(current_state, config=config):
        for node_name, node_output in event.items():
            status = node_output.get("status", "")
            console.print(f"[bold blue]► Agent Node:[/bold blue] [magenta]{node_name}[/magenta] | Status: [yellow]{status}[/yellow]")

            # Print AST breakdown
            if node_name == "ast_analyzer_node":
                files = node_output.get("files_to_migrate", [])
                dep_table = Table(title="AST Topological Migration Sequence", border_style="dim")
                dep_table.add_column("Order", style="cyan", justify="right")
                dep_table.add_column("Module File", style="green")
                for i, f in enumerate(files, 1):
                    dep_table.add_row(str(i), f)
                console.print(dep_table)

            # Print Sandbox Outcome
            elif node_name == "sandbox_execution_node":
                sb = node_output.get("sandbox_results", {})
                if sb.get("success"):
                    console.print(f"  [bold green]✔ Pytest Execution PASSED![/bold green] ({sb.get('tests_passed', 0)} passed)")
                else:
                    console.print(f"  [bold red]✖ Pytest Execution FAILED![/bold red] ({sb.get('tests_failed', 0)} failed)")
                    if sb.get("error_summary"):
                        console.print(Panel(sb['error_summary'], title="Diagnostic Error Summary", border_style="red"))

            # Print Self-Healer Loop
            elif node_name == "self_healer_node":
                retries = node_output.get("retry_count", 0)
                console.print(f"  [bold yellow]⚡ Closed-Loop Self-Healing Activated (Retry {retries}/{args.retries})[/bold yellow]")

            # Print Completed Module Diff
            elif node_name == "module_completed_node":
                completed = node_output.get("completed_files", [])
                if completed:
                    last_comp = completed[-1]
                    console.print(f"\n[bold green]✨ Module Modernization Complete:[/bold green] [bold]{last_comp['file_path']}[/bold]")
                    if last_comp.get("diff"):
                        console.print(Syntax(last_comp["diff"][:1200], "diff", theme="monokai", line_numbers=True))

            # Human-in-the-Loop Interruption
            elif node_name == "human_review_node":
                console.print("\n[bold red]🚨 Human Review Interruption Triggered![/bold red]")
                approved = Confirm.ask("Do you approve proceeding with this module migration?")
                graph.update_state(config, {"human_approved": approved, "human_approval_required": False})

            # Pull Request Generation
            elif node_name == "pr_generator_node":
                pr_md = node_output.get("pr_summary", "")
                console.print("\n" + "=" * 80)
                console.print(Panel(pr_md, title="[bold green]Executive Pull Request & Migration Changelog[/bold green]", border_style="green"))
                if args.git_branch:
                    final_state = graph.get_state(config).values
                    git_info = save_migration_to_git(
                        repo_root=target_dir,
                        completed_files=final_state.get("completed_files", []),
                        branch_name=args.git_branch,
                        tag_name=args.git_tag,
                        updated_requirements=(node_output.get("dependency_changes") or {}).get("updated_requirements"),
                        pr_summary=pr_md,
                    )
                    console.print(Panel(
                        f"[bold green]Branch:[/bold green] {git_info['branch']} (from {git_info['original_branch']})\n"
                        f"[bold green]Commit:[/bold green] {git_info['commit_sha']}\n"
                        f"[bold green]Tag:[/bold green] {git_info['tag'] or 'none'}\n"
                        f"[bold green]Files:[/bold green] {', '.join(git_info['files_written'])}",
                        title="[bold cyan]Saved Migrated Version to Git[/bold cyan]",
                        border_style="cyan",
                    ))

    if dual_mgr:
        dual_mgr.cleanup()

    console.print("\n[bold green]🎉 Migration Swarm Execution Completed Successfully![/bold green]\n")


if __name__ == "__main__":
    run_cli()
