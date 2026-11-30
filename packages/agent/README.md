# onboarded-agent

onboarded's domain map as agent tools: an MCP server, a guarded tool-calling loop, and
golden-set evals. Full guide: [`docs/development/agent.md`](../../docs/development/agent.md).

```bash
scripts/py -m onboarded_agent serve --tenant twenty          # MCP on stdio
scripts/py -m onboarded_agent ask --tenant twenty "Where are Microsoft tokens refreshed?"
scripts/py -m onboarded_agent eval --tenant twenty            # retrieval, no model
scripts/py -m onboarded_agent eval --tenant twenty --mode agent --provider azure
```

| Module | Role |
|---|---|
| `models.py` | Pydantic models for every tool result and the final `AgentAnswer` |
| `guardrails.py` | `Policy` (confinement, deny list, limits, budget), `redact`, `AuditLog` |
| `knowledge.py` | tenant loading, repo-root resolution (same rules as the zsh maps), BM25 index |
| `tools.py` | the read-only `Toolbox` shared by the MCP server and the loop |
| `server.py` | MCP server (Python SDK v2 `MCPServer`), read-only annotations, structured output |
| `llm.py` | Claude, Azure OpenAI, OpenAI-compatible, Ollama, replay; stdlib HTTP |
| `agent.py` | the loop: schema enforcement, grounding check, bounded retries, trace |
| `evals.py` | golden sets, retrieval and agent metrics, JSON + Markdown reports |

Tests: `cd packages/agent && ../../scripts/py -m pytest -q` (41 tests; MCP in memory, providers against a local fake API, no network).