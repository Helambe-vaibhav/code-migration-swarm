"""
tests/test_upgrade_rules.py
---------------------------
Unit tests verifying library-agnostic AST upgrade rule scanning and
requirements.txt version-pin bumping across multiple unrelated libraries.
"""

import json
from pathlib import Path

from code_migration_swarm.dependency_updater import compute_dependency_changes, format_dependency_report
from code_migration_swarm.upgrade_rules import (
    load_upgrade_profile,
    scan_source_with_profile,
    format_rules_for_prompt,
    extract_rules_from_warnings,
    generate_rules_from_changelog,
)


def test_generic_upgrade_rules_multiple_libraries(tmp_path: Path):
    rules_file = tmp_path / "rules.json"
    rules_file.write_text(json.dumps({
        "name": "multi_lib_upgrade",
        "description": "Upgrade arbitrary ML and internal libraries",
        "target_versions": {"transformers": ">=4.50.0", "acme-sdk": ">=3.0.0"},
        "rules": [
            {
                "id": "hf_adamw",
                "kind": "renamed_import",
                "package": "transformers",
                "old": "transformers.AdamW",
                "new": "torch.optim.AdamW",
                "note": "Removed in newer transformers",
            },
            {
                "id": "hf_eval_strategy",
                "kind": "renamed_keyword",
                "package": "transformers",
                "old": "evaluation_strategy",
                "new": "eval_strategy",
            },
            {
                "id": "internal_call",
                "kind": "renamed_call",
                "package": "acme-sdk",
                "old": "fetch_v1",
                "new": "fetch_v2",
            },
            {
                "id": "legacy_pattern",
                "kind": "deprecated_pattern",
                "package": "generic",
                "old": r"use_auth_token\s*=",
                "new": "token=",
            },
        ],
    }), encoding="utf-8")

    profile = load_upgrade_profile(str(rules_file))
    sample = """
from transformers import AdamW, TrainingArguments
import acme_sdk

def train():
    args = TrainingArguments(output_dir="out", evaluation_strategy="epoch", use_auth_token=True)
    return acme_sdk.fetch_v1(args)
"""
    findings = scan_source_with_profile(sample, profile)
    rule_ids = {f["rule_id"] for f in findings}

    assert rule_ids == {"hf_adamw", "hf_eval_strategy", "internal_call", "legacy_pattern"}

    prompt = format_rules_for_prompt(profile, findings)
    assert "Upgrade Profile: multi_lib_upgrade" in prompt
    assert "transformers>=4.50.0" in prompt
    assert "evaluation_strategy" in prompt
    assert "fetch_v2" in prompt


def test_version_pin_bumping_for_retained_packages():
    completed = [
        {
            "file_path": "train.py",
            "legacy_code": "import transformers\n",
            "migrated_code": "import transformers\n",
        }
    ]
    existing = "transformers==4.30.0\nnumpy==1.26.0\n"
    changes = compute_dependency_changes(
        completed,
        existing_requirements_text=existing,
        target_versions={"transformers": ">=4.50.0"},
    )
    assert changes["retained"] == ["transformers"]
    assert changes["bumped"] == ["transformers==4.30.0 -> transformers>=4.50.0"]
    assert "transformers>=4.50.0" in changes["updated_requirements"]
    assert "numpy==1.26.0" in changes["updated_requirements"]
    assert "Version Bumps" in format_dependency_report(changes)


def test_extract_rules_from_warnings():
    log = """
DeprecationWarning: `parse_obj` is deprecated; use `model_validate` instead.
ImportError: cannot import name 'AdamW' from 'transformers'
ModuleNotFoundError: No module named 'distutils'
"""
    profile = extract_rules_from_warnings(log, package="mixed")
    pairs = {(r.old, r.new) for r in profile.rules}
    assert ("parse_obj", "model_validate") in pairs
    assert ("transformers.AdamW", "<replace-per-release-notes>") in pairs
    assert ("distutils", "<install-or-stdlib-alternative>") in pairs


def test_generate_rules_from_changelog():
    class FakeLLM:
        def invoke(self, sys_prompt, user_prompt, temperature=0.0):
            return """```json
{
  "name": "hf_450",
  "description": "Upgrade transformers",
  "target_versions": {"transformers": ">=4.50.0"},
  "rules": [
    {"id": "eval_kw", "kind": "renamed_keyword", "package": "transformers", "old": "evaluation_strategy", "new": "eval_strategy", "note": "Renamed"}
  ]
}
```"""

    profile = generate_rules_from_changelog("evaluation_strategy was renamed to eval_strategy", FakeLLM(), package="transformers", target_version=">=4.50.0", name="hf_450")
    assert profile.name == "hf_450"
    assert profile.target_versions == {"transformers": ">=4.50.0"}
    assert len(profile.rules) == 1
    assert profile.rules[0].old == "evaluation_strategy"
    assert profile.rules[0].new == "eval_strategy"

