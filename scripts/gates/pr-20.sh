# shellcheck shell=bash
# shellcheck disable=SC2034,SC2154
# SC2034: PR_* entries are read by scripts/pr.sh, not here.
# SC2154: PY, REPO, API_URL, GATE_* are set by scripts/gates/lib.sh before this file is sourced.
# PR-20 — onboarded for AI agents: MCP server, guarded tool-calling loop, golden-set evals
PR_TITLE[20]="Agent — MCP server, guarded tool loop (Claude/Azure/OpenAI/Ollama), evals"
PR_BRANCH[20]="feat/agent-mcp"
PR_BASE[20]="feat/demo-mode"

_agent() { scripts/py -m onboarded_agent "$@"; }

_agent_tests() { ( cd packages/agent && ../../scripts/py -m pytest -q ); }

_agent_mcp_stdio() {  # a real MCP client over stdio: 8 read-only tools, a refusal reaches the model
  OB_AGENT_AUDIT=0 scripts/py - <<'PYEOF'
import anyio, sys
from mcp import Client
from mcp.client.stdio import StdioServerParameters
p = StdioServerParameters(command="scripts/py", args=["-m", "onboarded_agent", "serve", "--tenant", "generic"],
                          env={"OB_AGENT_AUDIT": "0", "PATH": __import__("os").environ["PATH"]})
async def main():
    async with Client(p) as c:
        tools = (await c.list_tools()).tools
        assert len(tools) == 8 and all(t.annotations.read_only_hint for t in tools), [t.name for t in tools]
        r = await c.call_tool("where", {"operation": "auth"})
        assert not r.is_error and r.structured_content["key"] == "auth"
        r = await c.call_tool("read_file", {"ref": "REPO-A:.env"})
        assert r.is_error and "denied_path" in r.content[0].text, r.content[0].text
    print("stdio MCP: 8 read-only tools, where ok, .env refused")
anyio.run(main)
PYEOF
}

_agent_replay() {  # the loop end to end without a model: schema retry, then an accepted answer
  local t; t=$(mktemp)
  cat >"$t" <<'EOF2'
[{"calls": [{"name": "where", "args": {"operation": "auth"}}]},
 {"calls": [{"name": "submit_answer", "args": {"answer": "too short", "files": [], "confidence": "sure"}}]},
 {"calls": [{"name": "submit_answer", "args": {"answer": "Authentication is AuthController plus AuthService in REPO-A.",
   "operation": "auth", "files": ["REPO-A:controllers/AuthController.cs"], "confidence": "medium"}}]}]
EOF2
  # generic's clones are absent here, so grounding rejects the cited file: expect exit 1, rejected
  local out rc
  out=$(OB_AGENT_AUDIT=0 _agent ask --tenant generic --provider replay --script "$t" --json "Where is auth?"); rc=$?
  rm -f "$t"
  echo "$out" | "$PY" -c 'import json,sys; r=json.load(sys.stdin); print(r["stop_reason"], r["schema_retries"], r["grounding_rejections"]); sys.exit(0 if (r["schema_retries"]>=1 and r["grounding_rejections"]==1 and not r["accepted"]) else 1)' &&
    [ "$rc" -eq 1 ]
}

gate_20() {
  step "agent: unit + MCP in-memory tests"     --needs-py mcp -- _agent_tests
  step "agent: ruff clean"                     --needs ruff   -- ruff check packages/agent
  step "agent: --version matches pyproject"    -- bash -c '[ "$(scripts/py -m onboarded_agent --version)" = "$(sed -n "s/^version = \"\(.*\)\"/\1/p" packages/agent/pyproject.toml)" ]'
  step "agent: tool schemas"                   -- bash -c 'OB_AGENT_AUDIT=0 scripts/py -m onboarded_agent tools --tenant generic --json | scripts/py -c "import json,sys; t=json.load(sys.stdin); assert len(t)==8 and t[-1][\"name\"]==\"submit_answer\""'
  step "agent: retrieval eval generic ≥ 0.8"   -- bash -c 'OB_HOME=$(mktemp -d) scripts/py -m onboarded_agent eval --tenant generic --min-hit1 0.8 >/dev/null'
  step "agent: golden sets validate"           -- bash -c 'for g in packages/core/tenants/*/evals/golden.jsonl; do t=$(basename "$(dirname "$(dirname "$g")")"); OB_HOME=$(mktemp -d) scripts/py -m onboarded_agent eval --tenant "$t" --json >/dev/null || exit 1; done'
  step "agent: replay loop (schema retry + grounding)" -- _agent_replay
  step "agent: stdio MCP server"               --needs-py mcp -- _agent_mcp_stdio
  step "agent: no SDK pins for model providers" -- no_match 'import (anthropic|openai)' packages/agent/src
}

smoke_20() {
  cat <<'EOF2'
- claude mcp add onboarded -- ob-agent serve --tenant <slug>; in Claude Code: /mcp shows 8 tools; ask "where do we refresh tokens?"
- ask it to read .env → refused with denied_path; ob-agent audit --tenant <slug> shows the refusal
- ob-agent ask --provider anthropic "…" (ANTHROPIC_API_KEY) and --provider azure (AZURE_OPENAI_*) on the same question
- ob-agent eval --mode agent --limit 5 → accuracy / grounded / p95 table; report under ~/.onboarded/agent/evals/
- ob-agent eval --mode retrieval on a real instance; misses fixed by glossary see_also, re-run shows the gain
EOF2
}