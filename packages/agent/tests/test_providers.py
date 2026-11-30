"""Wire-format tests for every provider against a local fake API (no network, no keys).

The fake server asserts what the real APIs require: auth headers, tool schema shape,
tool results linked to the call that asked for them, Azure's api-version and no `model`."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from onboarded_agent.agent import run_agent
from onboarded_agent.llm import make_provider

REF = "app:src/auth/msal-error.util.ts"
ANS = {"answer": "msal-error.util.ts lists invalid_grant as a permanent refresh error.",
       "operation": "token_refresh", "files": [REF], "confidence": "high"}


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        msgs = body["messages"]
        first = not any(m["role"] == "assistant" for m in msgs)
        try:
            if self.path.startswith("/v1/messages"):
                assert self.headers["x-api-key"] == "k" and self.headers["anthropic-version"]
                assert all("input_schema" in t for t in body["tools"])
                if not first:
                    tr = msgs[-1]["content"][0]
                    assert tr["type"] == "tool_result" and tr["tool_use_id"] == "t1"
                call = {"type": "tool_use", "id": "t1" if first else "t2",
                        "name": "read_file" if first else "submit_answer",
                        "input": {"ref": REF} if first else ANS}
                out = {"content": [call], "usage": {"input_tokens": 10, "output_tokens": 5}}
            else:
                assert all(t["type"] == "function" and "parameters" in t["function"] for t in body["tools"])
                if "/deployments/" in self.path:
                    assert self.headers["api-key"] == "k" and "api-version=" in self.path and "model" not in body
                else:
                    assert body["model"]
                if not first:
                    assert msgs[-1]["role"] == "tool" and msgs[-1]["tool_call_id"] == "c1"
                fn = {"name": "read_file", "arguments": json.dumps({"ref": REF})} if first else \
                     {"name": "submit_answer", "arguments": json.dumps(ANS)}
                out = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1" if first else "c2", "type": "function", "function": fn}]}}],
                       "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
            code = 200
        except AssertionError as e:
            out, code = {"error": f"fake API assertion failed: {e!r}"}, 400
        data = json.dumps(out).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def api():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.mark.parametrize("name,envvars", [
    ("anthropic", {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": "{u}"}),
    ("azure", {"AZURE_OPENAI_ENDPOINT": "{u}", "AZURE_OPENAI_API_KEY": "k", "AZURE_OPENAI_DEPLOYMENT": "gpt-4o"}),
    ("openai", {"OPENAI_API_KEY": "k", "OPENAI_BASE_URL": "{u}/v1"}),
    ("ollama", {"OLLAMA_HOST": "{u}"}),
])
def test_provider_round_trip(api, box, monkeypatch, name, envvars):
    for k, v in envvars.items():
        monkeypatch.setenv(k, v.format(u=api))
    run = run_agent("Which errors are permanent?", box, make_provider(name))
    assert run.accepted, run.stop_reason
    assert [c["name"] for c in run.tool_calls] == ["read_file"]
    assert run.input_tokens == 20 and run.output_tokens == 10


def test_missing_credentials_are_explicit(monkeypatch):
    from onboarded_agent.llm import ProviderError
    for k in ("ANTHROPIC_API_KEY", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_DEPLOYMENT"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
        make_provider("anthropic")
    with pytest.raises(ProviderError, match="AZURE_OPENAI_ENDPOINT"):
        make_provider("azure")