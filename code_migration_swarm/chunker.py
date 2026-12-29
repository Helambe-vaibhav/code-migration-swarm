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
