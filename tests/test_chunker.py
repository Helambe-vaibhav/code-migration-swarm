"""
tests/test_chunker.py
---------------------
Unit tests for AST-based large-file chunking and safe reassembly.
"""

from code_migration_swarm.chunker import split_module_into_chunks, reassemble_chunks, is_valid_python


def test_chunker_splits_and_reassembles_large_module():
    header = "import os\nimport sys\n\n"
    funcs = "\n".join(
        f"def func_{i}(x):\n" + ("    x = x + 1\n" * 15) + "    return x\n\n"
        for i in range(40)
    )
    code = header + funcs

    chunks = split_module_into_chunks(code, max_chunk_lines=200)
    assert len(chunks) >= 3
    assert chunks[0]["kind"] == "header"
    assert "import os" in chunks[0]["code"]

    reassembled = reassemble_chunks([c["code"] for c in chunks])
    assert is_valid_python(reassembled) is True
    assert "def func_0" in reassembled
    assert "def func_39" in reassembled
