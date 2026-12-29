"""
chunker.py
----------
AST-based top-level chunking for large Python files (>600 lines).
Splits a module into import/header + grouped top-level class/function blocks,
keeps each chunk safely under LLM output-token limits, and reassembles them
with safe per-chunk fallback to the original legacy code if a chunk fails syntax check.
"""

import ast
from typing import Dict, List


def split_module_into_chunks(source_code: str, max_chunk_lines: int = 350) -> List[Dict[str, str]]:
    """
    Splits a Python module into ordered chunks respecting top-level AST boundaries.
    Each item has `kind` ("header" | "body") and `code`.
    """
    lines = source_code.splitlines(keepends=True)
    if len(lines) <= max_chunk_lines:
        return [{"kind": "full", "code": source_code}]

    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return [{"kind": "full", "code": source_code}]

    header_nodes = []
    body_nodes = []
    seen_body = False
    for node in tree.body:
        is_header = isinstance(node, (ast.Import, ast.ImportFrom)) or (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        )
        if is_header and not seen_body:
            header_nodes.append(node)
        else:
            seen_body = True
            body_nodes.append(node)

    chunks: List[Dict[str, str]] = []
    last_end = 0

    if header_nodes:
        h_end = max(getattr(n, "end_lineno", n.lineno) for n in header_nodes)
        chunks.append({"kind": "header", "code": "".join(lines[:h_end])})
        last_end = h_end

    buf_start = last_end
    buf_end = last_end

    for node in body_nodes:
        n_end = getattr(node, "end_lineno", node.lineno)
        if buf_end > buf_start and (n_end - buf_start) > max_chunk_lines:
            chunks.append({"kind": "body", "code": "".join(lines[buf_start:buf_end])})
            buf_start = buf_end
        buf_end = n_end

    if buf_end > buf_start:
        chunks.append({"kind": "body", "code": "".join(lines[buf_start:len(lines)])})
    elif last_end < len(lines):
        chunks.append({"kind": "body", "code": "".join(lines[last_end:])})

    return [c for c in chunks if c["code"].strip()]


def is_valid_python(code: str) -> bool:
    try:
        ast.parse(code)
        return True
    except SyntaxError:
        return False


def reassemble_chunks(chunk_codes: List[str]) -> str:
    return "\n\n".join(c.rstrip() for c in chunk_codes if c.strip()) + "\n"


def transpile_file_in_chunks(
    transpiler,
    file_path: str,
    source_code: str,
    plan: str,
    ast_info: Dict,
    dep_context: str,
    relevant_pkgs: List[str],
    rules_context: str,
    max_chunk_lines: int = 350,
    log_fn=None,
) -> str:
    """Transpiles a large Python module chunk-by-chunk with per-chunk syntax fallback."""
    chunks = split_module_into_chunks(source_code, max_chunk_lines=max_chunk_lines)
    if log_fn:
        log_fn(f"Large file '{file_path}' ({len(source_code.splitlines())} lines) — chunked into {len(chunks)} AST blocks.")

    header_ctx = chunks[0]["code"] if chunks and chunks[0]["kind"] == "header" else ""
    parts: List[str] = []
    for idx, chunk in enumerate(chunks, 1):
        if chunk["kind"] == "header":
            parts.append(chunk["code"])
            continue
        chunk_plan = (
            f"{plan}\n\nIMPORTANT: This is chunk {idx}/{len(chunks)} of '{file_path}'. "
            "Output ONLY the migrated code for this chunk (do NOT repeat module imports)."
        )
        chunk_dep_ctx = (
            f"{dep_context}\n\n### Current File Header\n```python\n{header_ctx}\n```"
            if header_ctx
            else dep_context
        )
        out = transpiler.transpile(
            f"{file_path}#chunk{idx}",
            chunk["code"],
            chunk_plan,
            ast_info,
            dependency_context=chunk_dep_ctx,
            installed_packages=relevant_pkgs,
            upgrade_rules_context=rules_context,
        )
        if out and is_valid_python(out):
            parts.append(out)
        else:
            if log_fn:
                log_fn(f"Chunk {idx}/{len(chunks)} of '{file_path}' failed AST check — keeping legacy chunk.", "WARNING")
            parts.append(chunk["code"])

    migrated = reassemble_chunks(parts)
    return migrated if is_valid_python(migrated) else source_code
