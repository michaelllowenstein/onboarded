# onboarded for AI agents (PR-20)

`packages/agent` turns a tenant's domain map into tools an AI agent can use safely:

```
                 ┌──────────────── packages/agent ─────────────────┐
 Claude Code ─┐  │  server.py   MCP server (stdio), 8 read-only tools│
 Cursor     ──┼─►│  tools.py    Toolbox ─► guardrails.py Policy     │──► domain.json + instance clones
 any client ──┘  │  agent.py    tool loop · schema · grounding      │      (read-only)
 ob-agent ask ──►│  llm.py      Claude · Azure OpenAI · OpenAI · Ollama
 ob-agent eval ─►│  evals.py    golden sets · retrieval + agent     │──► ~/.onboarded/agent/{audit,evals}
                 └─────────────────────────────────────────────────┘
```

## Commands

| Command | What it does |
|---|---|
| `ob-agent tools --tenant T` | the tool list and JSON schemas (what a model sees) |
| `ob-agent search --tenant T "question"` | BM25 ranking of operations, glossary terms and statuses; no model |
| `ob-agent serve --tenant T` | MCP server on stdio |
| `ob-agent ask --tenant T "question" [--provider …]` | the guarded agent loop; prints the answer, cited files, tool calls, tokens, latency |
| `ob-agent eval --tenant T [--mode retrieval\|agent]` | golden-set evals; `--min-hit1` / `--min-accuracy` make it a gate |
| `ob-agent audit --tenant T` | the last tool calls, refusals included |

`--tenant` defaults to `$OB_TENANT`, which `obuse <slug>` sets. Shortcuts: `just agent …`,
`just agent-mcp`, `just agent-eval [retrieval|agent]`. In Nx: `npx nx run @onboarded/agent:eval`.

## Connect an MCP client

```bash
claude mcp add onboarded -- ~/develop/product/onboarded/scripts/py -m onboarded_agent serve --tenant twenty
```

The server finds the clones without your shell environment. It reads the instance env file
that `obi use` writes (`~/.onboarded/instances/<slug>.env`); real environment variables win.

## Guardrails

* **Read-only.** No tool writes, executes or reaches the network. Every tool carries the MCP
  `readOnlyHint` annotation.
* **Confinement.** A path is `repo:relative`. It is resolved, so symlinks and `..` count, and it
  must stay inside that repo's clone. Folder walks (`scan`, the grep fallback) skip symlinks
  that lead out of the clone.
* **Deny list.** Env files (`.env.example`/`.sample`/`.template`/`.schema` are allowed), keys,
  certificates, `.git`, `.ssh`, `.aws` and `.azure` are refused even inside a clone.
* **Redaction.** AWS, GitHub, Slack, Anthropic, OpenAI and Google keys, JWTs, Azure connection
  strings, URL credentials, quoted secrets and private keys are masked in every result. The
  number masked is reported; the values are never logged.
* **Limits.** 400 lines per read, 1 MB per file, 50 grep hits, 25 tool calls per `ask` run
  (10,000 for `serve`).
* **Audit.** One JSON line per call in `$OB_HOME/agent/audit-<tenant>.jsonl`, with redacted
  arguments, ok/error code, duration and result size. Set `OB_AGENT_AUDIT=0` to turn it off.
* **Prompt injection.** The system prompt and the server instructions mark file content as
  untrusted data. The guardrails don't depend on the model obeying that.

Refusals have stable codes (`denied_path`, `outside_root`, `unknown_repo`, `budget_exceeded`,
`not_found`, `bad_input`, `tool_error`). They reach the model as tool errors, not crashes.

## The agent loop

1. **Schema enforcement.** A run can only end through `submit_answer`, whose input schema is
   `AgentAnswer.model_json_schema()`. Arguments are validated with Pydantic, and a failure goes
   back to the model with the reason (2 retries). Prose without `submit_answer` gets nudged,
   with the same bound.
2. **Grounding.** Every cited `repo:path` must have been returned by a tool in this run and
   must exist in the clone. Otherwise the answer is rejected with the list of ungrounded refs.
3. **Providers.** All providers use stdlib HTTP with retries on 429/5xx (honouring
   `retry-after`), and there are no SDK pins.

| `--provider` | Environment |
|---|---|
| `anthropic` (default) | `ANTHROPIC_API_KEY`, optional `OB_AGENT_MODEL` (default `claude-sonnet-5-5`) |
| `azure` | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, optional `AZURE_OPENAI_API_VERSION` |
| `openai` | `OPENAI_API_KEY`, optional `OPENAI_BASE_URL` (any OpenAI-compatible server) |
| `ollama` | optional `OLLAMA_HOST`, `OB_AGENT_MODEL` (default `qwen3:8b`) |
| `replay` | `--script turns.json`: scripted turns for tests and rehearsal; never shown as a model run |

## Evals

The golden set lives at `packages/core/tenants/<slug>/evals/golden.jsonl`, one case per line:

```json
{"id": "refresh-ms", "question": "Where are Microsoft OAuth tokens refreshed?", "operation": "token_refresh",
 "files_any": ["twenty:packages/…/microsoft-api-refresh-tokens.service.ts"], "tags": ["auth"]}
```

* **retrieval**: deterministic, takes milliseconds, no model. Reports hit@1, hit@3, MRR,
  file_hit@1 and p50/p95. The PR-20 gate runs it on `generic` with `--min-hit1 0.8`.
* **agent**: one `ask` per case. Reports operation accuracy, file recall, grounded rate,
  first-try schema validity, guardrail refusals, mean tool calls, tokens and p50/p95 latency.

Every run writes a JSON report under `$OB_HOME/agent/evals/`.

**Fixing a miss.** Vocabulary belongs in the domain, not the ranking code. (`validate_domain.py` accepts operation keys in `see_also` from PR-20 on.) A glossary entry whose
`see_also` names an operation key lends that operation its words, for example `"gmail"` →
`google_connect`, `message_sync`. Add the term, re-run the eval, and keep a held-out file you
never tune on, so the gain is real.
