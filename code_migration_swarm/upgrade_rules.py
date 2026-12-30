"""
upgrade_rules.py
----------------
Library-agnostic AST deprecation scanner and upgrade-rule loader.
Works with ANY Python module/library (Hugging Face, PyTorch, Pydantic, Pandas,
LangChain, internal SDKs, etc.) via a simple JSON (or YAML, if PyYAML is installed)
upgrade profile.
"""

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class UpgradeRule(BaseModel):
    id: str
    kind: str  # "renamed_import" | "renamed_call" | "renamed_keyword" | "deprecated_pattern"
    package: str = ""
    old: str
    new: str
    note: str = ""


class UpgradeProfile(BaseModel):
    name: str = "custom_upgrade"
    description: str = ""
    target_versions: Dict[str, str] = Field(default_factory=dict)  # e.g. {"pkg": ">=2.0.0"}
    rules: List[UpgradeRule] = Field(default_factory=list)


def load_upgrade_profile(path: str) -> UpgradeProfile:
    """Load a generic UpgradeProfile from a JSON or YAML file."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "PyYAML is not installed. Use a .json rules file or install PyYAML."
            ) from exc
        raw = yaml.safe_load(text) or {}
    else:
        raw = json.loads(text)
    return UpgradeProfile.model_validate(raw)


def scan_source_with_profile(source_code: str, profile: UpgradeProfile) -> List[Dict[str, Any]]:
    """
    Deterministically scan Python source code via AST for every rule in `profile`.
    Returns a list of matched findings with line numbers and replacement guidance.
    """
    if not profile or not profile.rules:
        return []

    findings: List[Dict[str, Any]] = []
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        tree = None

    if tree is not None:
        for node in ast.walk(tree):
            # 1. Renamed imports (e.g. `from old_mod import X` or `import old_mod`)
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for rule in profile.rules:
                        if rule.kind == "renamed_import" and (
                            alias.name == rule.old or alias.name.startswith(rule.old + ".")
                        ):
                            findings.append(_finding(rule, getattr(node, "lineno", 0), alias.name))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                for alias in node.names:
                    full = f"{mod}.{alias.name}" if mod else alias.name
                    for rule in profile.rules:
                        if rule.kind == "renamed_import" and (
                            mod == rule.old or full == rule.old
                        ):
                            findings.append(_finding(rule, getattr(node, "lineno", 0), full))

            # 2. Renamed calls & keyword arguments
            elif isinstance(node, ast.Call):
                call_name = _unparse_safe(node.func)
                for rule in profile.rules:
                    if rule.kind == "renamed_call" and (
                        call_name == rule.old or call_name.endswith("." + rule.old)
                    ):
                        findings.append(_finding(rule, getattr(node, "lineno", 0), call_name))
                for kw in node.keywords:
                    if kw.arg:
                        for rule in profile.rules:
                            if rule.kind == "renamed_keyword" and kw.arg == rule.old:
                                findings.append(
                                    _finding(rule, getattr(node, "lineno", 0), f"{call_name}(..., {kw.arg}=...)")
                                )

    # 3. Generic regex/pattern rules (works even on comments or unusual syntax)
    for lineno, line in enumerate(source_code.splitlines(), start=1):
        for rule in profile.rules:
            if rule.kind == "deprecated_pattern" and re.search(rule.old, line):
                findings.append(_finding(rule, lineno, line.strip()))

    # Deduplicate while preserving order
    seen = set()
    unique: List[Dict[str, Any]] = []
    for f in findings:
        key = (f["rule_id"], f["line"], f["match"])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def _finding(rule: UpgradeRule, line: int, match: str) -> Dict[str, Any]:
    return {
        "rule_id": rule.id,
        "kind": rule.kind,
        "package": rule.package,
        "line": line,
        "match": match,
        "old": rule.old,
        "new": rule.new,
        "note": rule.note,
    }


def _unparse_safe(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def format_rules_for_prompt(
    profile: Optional[UpgradeProfile],
    findings: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Formats generic upgrade rules and matched AST findings for the TranspilerAgent."""
    if not profile:
        return ""

    lines = [f"Upgrade Profile: {profile.name}"]
    if profile.description:
        lines.append(f"Goal: {profile.description}")
    if profile.target_versions:
        versions_str = ", ".join(f"{k}{v}" for k, v in profile.target_versions.items())
        lines.append(f"Target Versions: {versions_str}")

    if findings:
        lines.append("\nDetected Deprecated Usages in This File (MUST migrate):")
        for f in findings:
            note_suffix = f" ({f['note']})" if f.get("note") else ""
            lines.append(f"- Line {f['line']}: `{f['old']}` -> `{f['new']}` [matched: `{f['match']}`]{note_suffix}")
    elif profile.rules:
        lines.append("\nActive Upgrade Rules (apply if relevant):")
        for r in profile.rules:
            note_suffix = f" ({r.note})" if r.note else ""
            lines.append(f"- [{r.kind}] `{r.old}` -> `{r.new}`{note_suffix}")

    return "\n".join(lines)


def extract_rules_from_warnings(output_text: str, package: str = "", name: str = "auto_warnings_profile") -> UpgradeProfile:
    """
    Deterministically parses Python/pytest `-W default` output to auto-capture
    DeprecationWarning, FutureWarning, and ImportError/ModuleNotFoundError lines
    into reusable UpgradeRules (0 LLM tokens).
    """
    rules: List[UpgradeRule] = []
    seen = set()

    # Pattern 1: "`old` (method|function|argument|...)? is deprecated; use `new`"
    dep_re = re.compile(
        r"`([A-Za-z_][A-Za-z0-9_.]*)`(?:\s+(?:method|function|argument|parameter|class|attribute|property|option|field|config))?\s+(?:is|has been)\s+deprecated[^.\n]*?(?:use|replaced by|prefer)\s+`?([A-Za-z_][A-Za-z0-9_.]*)`?",
        re.IGNORECASE,
    )
    # Pattern 2: "cannot import name 'X' from 'mod'"
    imp_re = re.compile(r"cannot import name ['\"]([^'\"]+)['\"] from ['\"]([^'\"]+)['\"]")
    # Pattern 3: "No module named 'mod'"
    mod_re = re.compile(r"No module named ['\"]([^'\"]+)['\"]")

    for line in output_text.splitlines():
        m = dep_re.search(line)
        if m:
            old, new = m.group(1), m.group(2)
            key = ("dep", old, new)
            if key not in seen and old != new:
                seen.add(key)
                kind = "renamed_import" if "." in old else "renamed_call"
                rules.append(UpgradeRule(id=f"warn_{len(rules)+1}", kind=kind, package=package, old=old, new=new, note=line.strip()[:160]))
            continue

        m = imp_re.search(line)
        if m:
            sym, mod = m.group(1), m.group(2)
            old = f"{mod}.{sym}"
            key = ("imp", old)
            if key not in seen:
                seen.add(key)
                rules.append(UpgradeRule(id=f"imp_{len(rules)+1}", kind="renamed_import", package=package or mod.split(".")[0], old=old, new="<replace-per-release-notes>", note=line.strip()[:160]))
            continue

        m = mod_re.search(line)
        if m:
            mod = m.group(1)
            key = ("mod", mod)
            if key not in seen:
                seen.add(key)
                rules.append(UpgradeRule(id=f"mod_{len(rules)+1}", kind="renamed_import", package=package or mod.split(".")[0], old=mod, new="<install-or-stdlib-alternative>", note=line.strip()[:160]))

    return UpgradeProfile(name=name, description="Auto-captured from runtime warnings/errors", rules=rules)


def generate_rules_from_changelog(
    changelog_text: str,
    llm,
    package: str = "",
    target_version: str = "",
    name: str = "changelog_upgrade",
) -> UpgradeProfile:
    """
    Uses an LLM once to convert release notes / CHANGELOG.md text into a validated
    UpgradeProfile JSON that can be reviewed and reused across many repositories.
    """
    sys_prompt = (
        "You convert library release notes / CHANGELOG text into a strict JSON object matching:\n"
        '{"name": str, "description": str, "target_versions": {pkg: spec}, "rules": '
        '[{"id": str, "kind": "renamed_import"|"renamed_call"|"renamed_keyword"|"deprecated_pattern", '
        '"package": str, "old": str, "new": str, "note": str}]}\n'
        "Return ONLY valid JSON inside a single ```json ... ``` block. Do not invent changes not in the text."
    )
    user_prompt = (
        f"Profile Name: {name}\n"
        f"Package: {package or 'auto'}\n"
        f"Target Version: {target_version or 'unspecified'}\n\n"
        f"Release Notes / Changelog:\n{changelog_text}"
    )
    raw = llm.invoke(sys_prompt, user_prompt, temperature=0.0)
    match = re.search(r"```(?:json)?\s*(.*?)```", raw, re.DOTALL)
    payload_text = match.group(1).strip() if match else raw.strip()
    data = json.loads(payload_text)
    return UpgradeProfile.model_validate(data)

