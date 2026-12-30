"""
ast_analyzer.py
---------------
AST-based static dependency analysis and legacy code pattern detection.
Computes topological dependency ordering for safe module migration sequencing.
"""

import ast
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Set
from graphlib import TopologicalSorter, CycleError

from .state import ASTAnalysisResult, ASTClassInfo, ASTFunctionInfo


class CodeASTAnalyzer:
    """
    Analyzes Python source trees via native AST parsing to build dependency DAGs,
    detect deprecated architectural patterns, and guide migration sequence.
    """

    DEPRECATED_PATTERNS = {
        "urllib2": "requests/urllib2: Legacy Python 2/3 urllib2 import; modern alternative: httpx or aiohttp",
        "requests": "requests: Synchronous blocking HTTP client; recommend migrating to async httpx.AsyncClient",
        "time.sleep": "time.sleep: Synchronous thread-blocking sleep; recommend asyncio.sleep()",
        "raw_sql_interpolation": "sql: Potentially unsafe string-formatted SQL query; recommend SQLAlchemy 2.0 ORM or asyncpg parameterized queries",
        "missing_type_hints": "typing: Function lacks explicit type annotations",
        "legacy_dict_methods": "dict: Deprecated dict methods (has_key, iteritems, itervalues)",
        "bare_except": "exception: Anti-pattern bare except clause",
    }

    def __init__(self, project_root: str):
        self.project_root = Path(project_root).resolve()

    def discover_python_files(self) -> List[Path]:
        """Finds all non-hidden python files excluding tests/venv (relative to project root)."""
        files = []
        for p in self.project_root.rglob("*.py"):
            rel_parts = p.relative_to(self.project_root).parts
            if any(part.startswith(".") or part in ("venv", ".venv", "__pycache__", "build", "dist") for part in rel_parts):
                continue
            files.append(p)
        return sorted(files)

    def _build_module_index(self, py_files: List[Path]):
        """
        Builds exact dotted-module -> relative POSIX path map and
        unambiguous stem -> relative path map for package-aware resolution.
        """
        module_to_rel: Dict[str, str] = {}
        stem_counts: Dict[str, List[str]] = {}
        rel_set: Set[str] = set()

        for f in py_files:
            rel_posix = f.relative_to(self.project_root).as_posix()
            rel_set.add(rel_posix)
            if f.name == "__init__.py":
                pkg_parts = f.relative_to(self.project_root).parts[:-1]
                if pkg_parts:
                    module_to_rel[".".join(pkg_parts)] = rel_posix
            else:
                mod_parts = list(f.relative_to(self.project_root).with_suffix("").parts)
                module_to_rel[".".join(mod_parts)] = rel_posix
                stem_counts.setdefault(f.stem, []).append(rel_posix)

        unique_stem_to_rel = {stem: paths[0] for stem, paths in stem_counts.items() if len(paths) == 1}
        return module_to_rel, unique_stem_to_rel, rel_set

    def _resolve_import_target(
        self,
        importing_file: Path,
        module_name: str,
        level: int,
        module_to_rel: Dict[str, str],
        unique_stem_to_rel: Dict[str, str],
        imported_names: List[str],
    ) -> List[str]:
        """Resolve an import or ImportFrom statement to exact relative file paths."""
        resolved: List[str] = []
        rel_dir_parts = list(importing_file.relative_to(self.project_root).parent.parts)

        if level > 0:
            # Relative import (e.g., from .utils import x -> level=1, from ..core.db import y -> level=2)
            up = level - 1
            if up > len(rel_dir_parts):
                return resolved
            base_parts = rel_dir_parts[: len(rel_dir_parts) - up] if up > 0 else list(rel_dir_parts)
            target_base = ".".join(base_parts + (module_name.split(".") if module_name else []))
            if target_base and target_base in module_to_rel:
                resolved.append(module_to_rel[target_base])
            for name in imported_names:
                sub = f"{target_base}.{name}" if target_base else name
                if sub in module_to_rel:
                    resolved.append(module_to_rel[sub])
            return resolved

        if not module_name:
            return resolved

        # 1. Exact dotted module match (e.g., pkg_a.utils)
        if module_name in module_to_rel:
            resolved.append(module_to_rel[module_name])
        # 2. Submodule import via `from pkg_a import utils`
        for name in imported_names:
            sub = f"{module_name}.{name}"
            if sub in module_to_rel:
                resolved.append(module_to_rel[sub])
        # 3. Walk parent prefixes (e.g., `from pkg_a.utils import helper` when module is pkg_a.utils)
        if not resolved:
            parts = module_name.split(".")
            for i in range(len(parts) - 1, 0, -1):
                prefix = ".".join(parts[:i])
                if prefix in module_to_rel:
                    resolved.append(module_to_rel[prefix])
                    break
        # 4. Unambiguous bare-stem fallback (ONLY if unique in repo)
        if not resolved:
            base_mod = module_name.split(".")[0]
            if base_mod in unique_stem_to_rel:
                resolved.append(unique_stem_to_rel[base_mod])

        return resolved

    def analyze_file(self, file_path: Path) -> ASTAnalysisResult:
        rel_path = file_path.relative_to(self.project_root).as_posix()
        try:
            content = file_path.read_text(encoding="utf-8")
            tree = ast.parse(content, filename=str(file_path))
        except Exception as e:
            return ASTAnalysisResult(
                file_path=rel_path,
                summary=f"AST parse error: {str(e)}"
            )

        imports: List[str] = []
        internal_deps: List[str] = []
        classes: List[ASTClassInfo] = []
        functions: List[ASTFunctionInfo] = []
        deprecated: List[str] = []
        complexity = 1

        py_files = self.discover_python_files()
        module_to_rel, unique_stem_to_rel, _ = self._build_module_index(py_files)

        for node in ast.walk(tree):
            # Complexity increment
            if isinstance(node, (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.With, ast.Assert)):
                complexity += 1

            # Imports
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
                    for target_rel in self._resolve_import_target(
                        file_path, alias.name, 0, module_to_rel, unique_stem_to_rel, []
                    ):
                        if target_rel != rel_path:
                            internal_deps.append(target_rel)
                    if alias.name in ("urllib2", "requests"):
                        deprecated.append(self.DEPRECATED_PATTERNS.get(alias.name, alias.name))

            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                if mod_name:
                    imports.append(mod_name)
                imported_names = [a.name for a in node.names if a.name != "*"]
                for target_rel in self._resolve_import_target(
                    file_path, mod_name, node.level, module_to_rel, unique_stem_to_rel, imported_names
                ):
                    if target_rel != rel_path:
                        internal_deps.append(target_rel)
                if mod_name in ("urllib2", "requests"):
                    deprecated.append(self.DEPRECATED_PATTERNS.get(mod_name, mod_name))

            # Classes
            elif isinstance(node, ast.ClassDef):
                bases = [ast.unparse(b) for b in node.bases]
                methods = [m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
                doc = ast.get_docstring(node)
                classes.append(ASTClassInfo(name=node.name, bases=bases, methods=methods, docstring=doc))

            # Functions (module-level)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = [a.arg for a in node.args.args]
                has_hints = any(a.annotation is not None for a in node.args.args) or (node.returns is not None)
                if not has_hints and len(args) > 0 and args != ["self"] and args != ["cls"]:
                    deprecated.append(f"Function '{node.name}' lacks type annotations.")

                calls = []
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Call):
                        call_repr = ast.unparse(sub.func)
                        calls.append(call_repr)
                        if "time.sleep" in call_repr:
                            deprecated.append(self.DEPRECATED_PATTERNS["time.sleep"])
                        if any(term in call_repr.lower() for term in ("execute", "cursor")) and "%" in ast.unparse(sub):
                            deprecated.append(self.DEPRECATED_PATTERNS["raw_sql_interpolation"])

                functions.append(ASTFunctionInfo(
                    name=node.name,
                    args=args,
                    is_async=isinstance(node, ast.AsyncFunctionDef),
                    docstring=ast.get_docstring(node),
                    has_type_hints=has_hints,
                    calls=calls[:15]
                ))

            # Bare except
            elif isinstance(node, ast.ExceptHandler):
                if node.type is None:
                    deprecated.append(self.DEPRECATED_PATTERNS["bare_except"])

        return ASTAnalysisResult(
            file_path=rel_path,
            imports=sorted(list(set(imports))),
            internal_dependencies=sorted(list(set(internal_deps))),
            classes=classes,
            functions=functions,
            deprecated_patterns=sorted(list(set(deprecated))),
            cyclomatic_complexity=complexity,
            summary=f"{len(classes)} classes, {len(functions)} functions, {len(deprecated)} legacy patterns detected."
        )

    def build_dependency_graph(self) -> Dict[str, List[str]]:
        """
        Maps relative POSIX file paths to exact relative paths they depend on.
        """
        py_files = self.discover_python_files()
        _, _, rel_set = self._build_module_index(py_files)
        graph: Dict[str, List[str]] = {}

        for f in py_files:
            rel = f.relative_to(self.project_root).as_posix()
            analysis = self.analyze_file(f)
            deps = [dep for dep in analysis.internal_dependencies if dep in rel_set and dep != rel]
            graph[rel] = sorted(list(set(deps)))

        return graph

    def get_migration_order(self) -> List[str]:
        """
        Returns list of file paths in topological migration order (leaf modules first).
        """
        graph = self.build_dependency_graph()
        # TopologicalSorter expects node: {predecessors}
        sorter = TopologicalSorter()
        for node, deps in graph.items():
            sorter.add(node, *deps)

        try:
            order = list(sorter.static_order())
            return order
        except CycleError:
            # Fallback to depth/complexity order if circular imports exist
            return sorted(list(graph.keys()), key=lambda k: len(graph[k]))


def extract_public_signatures(source_code: str) -> str:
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


def is_pure_reexport_init(file_path: str, source_code: str) -> bool:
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
            continue
        if isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
            continue
        return False
    return True


def run_ruff_prepass(source_code: str, file_path: str = "module.py") -> str:
    """
    Deterministic zero-token pre-pass using `ruff check --select UP,FURB,SIM --fix`.
    Automatically modernizes syntax and simplifies boilerplate before calling any LLM.
    Returns original source unchanged if `ruff` is not installed.
    """
    ruff_bin = shutil.which("ruff")
    if not ruff_bin:
        candidate = Path(sys.executable).parent / "ruff"
        ruff_bin = str(candidate) if candidate.exists() else None
    if not ruff_bin:
        return source_code

    try:
        proc = subprocess.run(
            [
                ruff_bin,
                "check",
                "--select", "UP,FURB,SIM,F401",
                "--target-version", "py312",
                "--fix",
                "--exit-zero",
                "--stdin-filename", file_path,
                "-",
            ],
            input=source_code,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout
    except Exception:
        pass
    return source_code
