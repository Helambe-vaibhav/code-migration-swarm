"""
dependency_updater.py
---------------------
Deterministic AST-based dependency tracker for target repositories.
Compares third-party imports before vs after migration and computes an updated
requirements.txt while ignoring Python stdlib and internal repo modules.
"""

import ast
import re
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
from typing import Any, Dict, List, Optional, Set


# Common import-name -> PyPI distribution name mappings
IMPORT_TO_PYPI: Dict[str, str] = {
    "yaml": "PyYAML",
    "PIL": "Pillow",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4",
    "dotenv": "python-dotenv",
    "dateutil": "python-dateutil",
    "jwt": "PyJWT",
    "fitz": "PyMuPDF",
}


def extract_top_level_imports(source_code: str) -> Set[str]:
    """Return top-level imported module names from Python source code."""
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return set()

    found: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            # Skip relative imports (always internal)
            if node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    return found


def _filter_third_party(imports: Set[str], internal_modules: Set[str]) -> Set[str]:
    stdlib = sys.stdlib_module_names
    return {
        mod for mod in imports
        if mod and mod not in stdlib and mod not in internal_modules and not mod.startswith("_")
    }


def _to_pypi_name(import_name: str) -> str:
    return IMPORT_TO_PYPI.get(import_name, import_name)


def _installed_version_spec(pkg_name: str) -> str:
    try:
        ver = version(pkg_name)
        return f"{pkg_name}>={ver}"
    except PackageNotFoundError:
        return pkg_name


def _parse_req_name(line: str) -> Optional[str]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or stripped.startswith("-"):
        return None
    match = re.match(r"([A-Za-z0-9_.\-]+)", stripped)
    return match.group(1).lower().replace("_", "-") if match else None


def compute_dependency_changes(
    completed_files: List[Dict],
    existing_requirements_text: str = "",
    target_versions: Optional[Dict[str, str]] = None,
) -> Dict:
    """
    Computes added, removed, retained, and version-bumped third-party dependencies
    across migrated files and builds an updated requirements.txt string.
    """
    target_versions = target_versions or {}
    target_norm = {k.lower().replace("_", "-"): (k, v) for k, v in target_versions.items()}

    internal_modules: Set[str] = set()
    legacy_imports: Set[str] = set()
    migrated_imports: Set[str] = set()

    for item in completed_files:
        fp = Path(item.get("file_path", ""))
        if fp.stem and fp.stem != "__init__":
            internal_modules.add(fp.stem)
        if fp.parts and len(fp.parts) > 1:
            internal_modules.add(fp.parts[0])
        legacy_imports |= extract_top_level_imports(item.get("legacy_code", ""))
        migrated_imports |= extract_top_level_imports(item.get("migrated_code", ""))

    legacy_tp = {_to_pypi_name(m) for m in _filter_third_party(legacy_imports, internal_modules)}
    migrated_tp = {_to_pypi_name(m) for m in _filter_third_party(migrated_imports, internal_modules)}

    added = sorted(migrated_tp - legacy_tp, key=str.lower)
    removed = sorted(legacy_tp - migrated_tp, key=str.lower)
    retained = sorted(legacy_tp & migrated_tp, key=str.lower)

    removed_norm = {r.lower().replace("_", "-") for r in removed}
    existing_lines = existing_requirements_text.splitlines() if existing_requirements_text else []
    existing_names: Set[str] = set()
    updated_lines: List[str] = []
    bumped: List[str] = []

    for line in existing_lines:
        req_name = _parse_req_name(line)
        if req_name:
            existing_names.add(req_name)
            if req_name in removed_norm:
                updated_lines.append(f"# REMOVED_BY_MIGRATION: {line}")
                continue
            if req_name in target_norm:
                orig_name, spec = target_norm[req_name]
                new_line = f"{orig_name}{spec}"
                if new_line != line.strip():
                    bumped.append(f"{line.strip()} -> {new_line}")
                updated_lines.append(new_line)
                continue
        updated_lines.append(line)

    # Ensure newly introduced third-party deps are appended
    for pkg in added:
        pkg_norm = pkg.lower().replace("_", "-")
        if pkg_norm not in existing_names:
            if pkg_norm in target_norm:
                orig_name, spec = target_norm[pkg_norm]
                updated_lines.append(f"{orig_name}{spec}")
            else:
                updated_lines.append(_installed_version_spec(pkg))
            existing_names.add(pkg_norm)

    # If no existing requirements.txt, also include retained deps
    if not existing_lines:
        for pkg in retained:
            pkg_norm = pkg.lower().replace("_", "-")
            if pkg_norm not in existing_names:
                if pkg_norm in target_norm:
                    orig_name, spec = target_norm[pkg_norm]
                    updated_lines.append(f"{orig_name}{spec}")
                    bumped.append(f"{pkg} -> {orig_name}{spec}")
                else:
                    updated_lines.append(_installed_version_spec(pkg))
                existing_names.add(pkg_norm)

    return {
        "added": added,
        "removed": removed,
        "retained": retained,
        "bumped": bumped,
        "updated_requirements": "\n".join(updated_lines).strip() + ("\n" if updated_lines else ""),
    }


def check_dependency_conflicts(requirements_text: str, timeout: int = 30) -> Dict[str, Any]:
    """
    Runs a non-destructive dry-run dependency resolution check using `uv pip compile`
    (preferred) or `pip install --dry-run` to detect transitive version conflicts.
    """
    if not requirements_text.strip():
        return {"ok": True, "resolver": "none", "conflicts": None}

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
        tmp.write(requirements_text)
        req_path = Path(tmp.name)

    try:
        uv_bin = shutil.which("uv")
        if uv_bin:
            resolver = "uv"
            cmd = [uv_bin, "pip", "compile", "--quiet", "--color", "never", str(req_path)]
        else:
            resolver = "pip"
            cmd = [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--dry-run",
                "--quiet",
                "--disable-pip-version-check",
                "-r",
                str(req_path),
            ]

        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0:
            return {"ok": True, "resolver": resolver, "conflicts": None}
        detail = (proc.stderr or proc.stdout).strip()
        return {"ok": False, "resolver": resolver, "conflicts": detail[-1200:] if detail else "Resolution failed."}
    except subprocess.TimeoutExpired:
        return {"ok": False, "resolver": "timeout", "conflicts": f"Dependency check timed out after {timeout}s."}
    except Exception as exc:
        return {"ok": False, "resolver": "error", "conflicts": str(exc)}
    finally:
        req_path.unlink(missing_ok=True)


def format_dependency_report(dep_changes: Dict) -> str:
    added = dep_changes.get("added", [])
    removed = dep_changes.get("removed", [])
    retained = dep_changes.get("retained", [])
    bumped = dep_changes.get("bumped", [])
    conflict_check = dep_changes.get("conflict_check")

    lines = ["\n\n### Dependency Changes"]
    if not added and not removed and not retained and not bumped:
        lines.append("- No third-party dependency changes (stdlib only).")
    if added:
        lines.append(f"- **Added:** {', '.join(f'`{p}`' for p in added)}")
    if bumped:
        lines.append(f"- **Version Bumps:** {', '.join(f'`{b}`' for b in bumped)}")
    if removed:
        lines.append(f"- **Removed (commented out):** {', '.join(f'`{p}`' for p in removed)}")
    if retained:
        lines.append(f"- **Retained:** {', '.join(f'`{p}`' for p in retained)}")
    if conflict_check:
        if conflict_check.get("ok"):
            lines.append(f"- **Transitive Conflict Check ({conflict_check['resolver']}):** PASSED")
        else:
            lines.append(f"- **Transitive Conflict Check ({conflict_check['resolver']}):** CONFLICT DETECTED")
            lines.append(f"  ```\n  {conflict_check.get('conflicts', '')}\n  ```")
    return "\n".join(lines) + "\n"
