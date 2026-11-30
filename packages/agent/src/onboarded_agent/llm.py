"""
llm.py — model providers for the agent loop, stdlib HTTP only (no SDK pins).

    anthropic   Claude Messages API              ANTHROPIC_API_KEY  [OB_AGENT_MODEL]
    azure       Azure OpenAI chat completions    AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY,
                                                 AZURE_OPENAI_DEPLOYMENT [AZURE_OPENAI_API_VERSION]
    openai      any OpenAI-compatible endpoint   OPENAI_API_KEY [OPENAI_BASE_URL, OB_AGENT_MODEL]
    ollama      local models via Ollama          [OLLAMA_HOST, OB_AGENT_MODEL]  (OpenAI-compatible)
    replay      scripted turns from a JSON file  (tests, offline demos)

Each provider keeps the conversation in its own wire format and returns a
normalised `Turn`. The loop never sees provider-specific shapes.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Turn:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]


class ProviderError(RuntimeError):
    pass


def _post(url: str, body: dict[str, Any], headers: dict[str, str], timeout: float = 120,
          retries: int = 3) -> dict[str, Any]:
    data = json.dumps(body).encode()
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"content-type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:500]
            if e.code in (429, 500, 502, 503, 529) and attempt < retries:
                wait = float(e.headers.get("retry-after") or 2 ** attempt)
                time.sleep(min(wait, 30))
                continue
            raise ProviderError(f"HTTP {e.code} from {url.split('?')[0]}: {detail}") from e
        except urllib.error.URLError as e:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise ProviderError(f"cannot reach {url.split('?')[0]}: {e.reason}") from e
    raise ProviderError("unreachable")


class Provider:
    name = "base"
    model = ""

    def start(self, system: str, user: str) -> None: ...
    def step(self, tools: list[ToolSpec]) -> Turn: ...
    def add_results(self, results: list[tuple[ToolCall, str, bool]]) -> None: ...


class Anthropic(Provider):
    name = "anthropic"

    def __init__(self, model: str | None = None):
        self.key = os.environ.get("ANTHROPIC_API_KEY") or ""
        if not self.key:
            raise ProviderError("set ANTHROPIC_API_KEY")
        self.model = model or os.environ.get("OB_AGENT_MODEL") or "claude-sonnet-5-5"
        self.url = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        self.system, self.messages = "", []

    def start(self, system: str, user: str) -> None:
        self.system, self.messages = system, [{"role": "user", "content": user}]

    def step(self, tools: list[ToolSpec]) -> Turn:
        r = _post(self.url, {
            "model": self.model, "max_tokens": 2048, "system": self.system, "messages": self.messages,
            "tools": [{"name": t.name, "description": t.description, "input_schema": t.schema} for t in tools],
        }, {"x-api-key": self.key, "anthropic-version": "2023-06-01"})
        self.messages.append({"role": "assistant", "content": r["content"]})
        u = r.get("usage", {})
        return Turn(text="".join(b.get("text", "") for b in r["content"] if b["type"] == "text"),
                    calls=[ToolCall(b["id"], b["name"], b.get("input") or {})
                           for b in r["content"] if b["type"] == "tool_use"],
                    input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0))

    def add_results(self, results: list[tuple[ToolCall, str, bool]]) -> None:
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": out, "is_error": err}
            for c, out, err in results]})


class OpenAIChat(Provider):
    """Chat Completions wire format: Azure OpenAI, OpenAI, Ollama, vLLM, LM Studio."""

    def __init__(self, url: str, headers: dict[str, str], model: str, name: str):
        self.url, self.headers, self.model, self.name = url, headers, model, name
        self.messages: list[dict[str, Any]] = []

    @classmethod
    def azure(cls, model: str | None = None) -> "OpenAIChat":
        ep = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
        key = os.environ.get("AZURE_OPENAI_API_KEY", "")
        dep = model or os.environ.get("AZURE_OPENAI_DEPLOYMENT", "")
        if not (ep and key and dep):
            raise ProviderError("set AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY and AZURE_OPENAI_DEPLOYMENT")
        ver = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-10-21")
        return cls(f"{ep}/openai/deployments/{dep}/chat/completions?api-version={ver}",
                   {"api-key": key}, dep, "azure")

    @classmethod
    def openai(cls, model: str | None = None) -> "OpenAIChat":
        key = os.environ.get("OPENAI_API_KEY", "")
        base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        if not key and "api.openai.com" in base:
            raise ProviderError("set OPENAI_API_KEY (or OPENAI_BASE_URL for a compatible server)")
        return cls(f"{base}/chat/completions", {"authorization": f"Bearer {key}"} if key else {},
                   model or os.environ.get("OB_AGENT_MODEL", "gpt-4.1"), "openai")

    @classmethod
    def ollama(cls, model: str | None = None) -> "OpenAIChat":
        host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        return cls(f"{host}/v1/chat/completions", {}, model or os.environ.get("OB_AGENT_MODEL", "qwen3:8b"),
                   "ollama")

    def start(self, system: str, user: str) -> None:
        self.messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def step(self, tools: list[ToolSpec]) -> Turn:
        body: dict[str, Any] = {"messages": self.messages, "tools": [
            {"type": "function", "function": {"name": t.name, "description": t.description,
                                              "parameters": t.schema}} for t in tools]}
        if self.name != "azure":
            body["model"] = self.model
        r = _post(self.url, body, self.headers)
        msg = r["choices"][0]["message"]
        self.messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"__invalid_json__": c["function"].get("arguments")}
            calls.append(ToolCall(c["id"], c["function"]["name"], args))
        u = r.get("usage") or {}
        return Turn(text=msg.get("content") or "", calls=calls,
                    input_tokens=u.get("prompt_tokens", 0), output_tokens=u.get("completion_tokens", 0))

    def add_results(self, results: list[tuple[ToolCall, str, bool]]) -> None:
        for c, out, err in results:
            self.messages.append({"role": "tool", "tool_call_id": c.id,
                                  "content": ("ERROR: " if err else "") + out})


class Replay(Provider):
    """Plays back a list of turns: [{"text": "...", "calls": [{"name": ..., "args": {...}}]}, ...]."""
    name = "replay"

    def __init__(self, turns: list[dict[str, Any]]):
        self.turns, self.i, self.model = turns, 0, "replay"
        self.results: list[list[tuple[ToolCall, str, bool]]] = []

    @classmethod
    def from_file(cls, path: str | Path) -> "Replay":
        return cls(json.loads(Path(path).read_text()))

    def start(self, system: str, user: str) -> None:
        self.i = 0

    def step(self, tools: list[ToolSpec]) -> Turn:
        if self.i >= len(self.turns):
            return Turn(text="(replay exhausted)")
        t = self.turns[self.i]
        self.i += 1
        return Turn(text=t.get("text", ""), calls=[
            ToolCall(f"call_{self.i}_{n}", c["name"], c.get("args", {})) for n, c in enumerate(t.get("calls", []))])

    def add_results(self, results: list[tuple[ToolCall, str, bool]]) -> None:
        self.results.append(results)


PROVIDERS = ("anthropic", "azure", "openai", "ollama", "replay")


def make_provider(name: str, model: str | None = None, script: str | None = None) -> Provider:
    if name == "anthropic":
        return Anthropic(model)
    if name == "azure":
        return OpenAIChat.azure(model)
    if name == "openai":
        return OpenAIChat.openai(model)
    if name == "ollama":
        return OpenAIChat.ollama(model)
    if name == "replay":
        if not script:
            raise ProviderError("--provider replay needs --script FILE")
        return Replay.from_file(script)
    raise ProviderError(f"unknown provider {name!r} (choose: {', '.join(PROVIDERS)})")