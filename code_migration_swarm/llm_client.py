"""
llm_client.py
-------------
Unified LLM client interface supporting:
1. Google Antigravity CLI (`agy -p`)
2. OpenAI API
3. Deterministic Mock Provider (for offline testing & CI/CD)
"""

import os
import re
import shutil
import subprocess
from typing import Optional
import httpx


class LLMClient:
    """Base interface for all LLM providers in the swarm."""

    def invoke(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        raise NotImplementedError


class AgyClient(LLMClient):
    """Interacts with Google Antigravity CLI (`agy --print`) for zero-Ollama, zero-API-key reasoning."""

    def __init__(
        self,
        model: Optional[str] = None,
        effort: str = "low",
        timeout: int = 180,
        agy_bin: Optional[str] = None,
    ):
        self.model = model
        self.effort = effort
        self.timeout = timeout
        self.agy_bin = agy_bin or shutil.which("agy") or "/home/user/.local/bin/agy"

    def invoke(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        combined_prompt = (
            f"System Instructions:\n{system_prompt}\n\n"
            f"User Request:\n{user_prompt}\n\n"
            "IMPORTANT: Do NOT call any tools, do NOT read or edit any files. "
            "Respond directly with the requested output only."
        )
        prompt_bytes = len(combined_prompt.encode("utf-8"))
        tmp_prompt_path = None
        try:
            if prompt_bytes < 100_000:
                prompt_arg = combined_prompt
            else:
                import tempfile
                with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
                    tmp.write(combined_prompt)
                    tmp_prompt_path = tmp.name
                prompt_arg = (
                    f"Read the complete prompt saved at {tmp_prompt_path} and respond "
                    "directly with the requested output only."
                )

            cmd = [
                self.agy_bin,
                "-p",
                prompt_arg,
                "--disable-slash-commands",
                "--print-timeout",
                f"{self.timeout}s",
                "--effort",
                self.effort,
            ]
            if self.model:
                cmd.extend(["--model", self.model])

            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=self.timeout + 15,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"agy failed (exit {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")
            return proc.stdout.strip()
        finally:
            if tmp_prompt_path:
                try:
                    os.unlink(tmp_prompt_path)
                except OSError:
                    pass


class OpenAIClient(LLMClient):
    """Interacts with OpenAI API using standard HTTP or langchain_openai."""

    def __init__(self, api_key: Optional[str] = None, model: str = "gpt-4o-mini"):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.model = model

    def invoke(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is not configured.")
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            "temperature": temperature
        }
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"]


class MockClient(LLMClient):
    """
    Deterministic rule-driven mock provider for offline demonstrations,
    regression tests, and CI/CD validation without requiring an active LLM.
    """

    def invoke(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        sys_lower = system_prompt.lower()
        user_lower = user_prompt.lower()

        # 1. Test Synthesizer
        if "qa automation" in sys_lower or "test-driven development" in sys_lower or "synthesize a" in user_lower:
            match = re.search(r"importable as '([^']+)'", user_prompt)
            mod_stem = match.group(1) if match else "target_module"
            return (
                f"```python\n"
                f"import pytest\n"
                f"import asyncio\n"
                f"from {mod_stem} import ModernRecord, process_record\n\n"
                f"@pytest.mark.asyncio\n"
                f"async def test_{mod_stem}_record_success():\n"
                f"    res = await process_record('rec_001', {{'amount': 100}})\n"
                f"    assert res.id == 'rec_001'\n"
                f"    assert res.status == 'PROCESSED'\n"
                f"    assert res.metadata['amount'] == 100\n"
                f"```"
            )

        # 2. Self Healer
        if "diagnostic & autonomous" in sys_lower or "traceback" in user_lower or "self-healer" in user_lower:
            return (
                "```python\n"
                "from typing import Optional, Dict, Any\n"
                "from pydantic import BaseModel\n"
                "import asyncio\n\n"
                "class ModernRecord(BaseModel):\n"
                "    id: str\n"
                "    status: str = 'ACTIVE'\n"
                "    metadata: Dict[str, Any] = {}\n\n"
                "async def process_record(record_id: str, payload: Dict[str, Any]) -> ModernRecord:\n"
                "    await asyncio.sleep(0.01)\n"
                "    return ModernRecord(id=record_id, status='PROCESSED', metadata=payload)\n"
                "```"
            )

        # 3. Transpiler
        if "code transpilation" in sys_lower or "transpile" in user_lower or "modernized, typed" in user_lower:
            return (
                "```python\n"
                "\"\"\"\n"
                "Modernized asynchronous module.\n"
                "Refactored with strict typing, Pydantic schemas, and non-blocking I/O.\n"
                "\"\"\"\n"
                "from typing import Optional, Dict, Any, List\n"
                "from pydantic import BaseModel, Field\n"
                "import asyncio\n\n"
                "class ModernRecord(BaseModel):\n"
                "    id: str\n"
                "    status: str = 'ACTIVE'\n"
                "    metadata: Dict[str, Any] = Field(default_factory=dict)\n\n"
                "async def process_record(record_id: str, payload: Dict[str, Any]) -> ModernRecord:\n"
                "    await asyncio.sleep(0.01)\n"
                "    return ModernRecord(id=record_id, status='PROCESSED', metadata=payload)\n"
                "```"
            )

        # 4. Architect
        if "principal software architect" in sys_lower or "architectural migration" in user_lower:
            return (
                "### Architectural Migration Strategy\n"
                "1. **Contract Invariant**: Maintain existing public interface and return payloads.\n"
                "2. **Async Modernization**: Convert blocking I/O into native `async/await` coroutines using `asyncio` and `httpx.AsyncClient`.\n"
                "3. **Type Safety**: Apply strict Pydantic v2 schemas and explicit Python 3.12 type annotations.\n"
                "4. **Error Handling**: Replace bare excepts with domain-specific exceptions.\n"
            )

        # 5. Reviewer
        if "code reviewer" in sys_lower or "pull request" in user_lower:
            return (
                "## 🚀 Automated Refactoring & Migration Summary\n\n"
                "### Key Changes:\n"
                "- Converted synchronous blocking calls to native async coroutines.\n"
                "- Integrated Pydantic v2 models for schema validation.\n"
                "- Synthesized 100% passing pytest suites with boundary assertions.\n"
                "- Verified zero cyclomatic regressions across all target modules.\n"
            )

        return "Processed successfully."


def get_llm_client(provider: str = "agy", model: Optional[str] = None) -> LLMClient:
    """Factory to instantiate the appropriate LLM client."""
    provider_clean = provider.lower().strip()
    if provider_clean == "agy":
        return AgyClient(model=model)
    elif provider_clean == "openai":
        target_model = model or "gpt-4o-mini"
        return OpenAIClient(model=target_model)
    elif provider_clean == "mock":
        return MockClient()
    else:
        return AgyClient(model=model)


def extract_code_block(text: str, default_lang: str = "python") -> str:
    """Extracts code block from LLM markdown response."""
    pattern = rf"```{default_lang}?\n(.*?)```"
    match = re.search(pattern, text, re.DOTALL)
    if match:
        return match.group(1).strip()
    # Fallback if no fence
    lines = text.strip().splitlines()
    filtered = [l for l in lines if not l.startswith("```")]
    return "\n".join(filtered).strip()
