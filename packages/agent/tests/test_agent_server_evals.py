import json

import anyio
from mcp import Client

from onboarded_agent import evals
from onboarded_agent.agent import SUBMIT, run_agent
from onboarded_agent.llm import Replay
from onboarded_agent.server import build_server

REF = "app:src/auth/refresh-tokens.service.ts"
GOOD = {"answer": "RefreshTokensService refreshes tokens and treats invalid_grant as permanent.",
        "operation": "token_refresh", "files": [REF], "confidence": "high"}


def test_submit_schema_is_the_pydantic_schema():
    assert set(SUBMIT.schema["required"]) == {"answer", "files", "confidence"}
    assert SUBMIT.schema["properties"]["confidence"]["enum"] == ["low", "medium", "high"]


def test_happy_path(box):
    p = Replay([{"calls": [{"name": "search", "args": {"query": "token refresh"}}]},
                {"calls": [{"name": "where", "args": {"operation": "token_refresh"}}]},
                {"calls": [{"name": "submit_answer", "args": GOOD}]}])
    run = run_agent("Where are tokens refreshed?", box, p)
    assert run.accepted and run.stop_reason == "answered"
    assert [c["name"] for c in run.tool_calls] == ["search", "where"]
    assert run.schema_retries == 0 and run.grounding_rejections == 0


def test_schema_violation_is_retried(box):
    bad = {**GOOD, "confidence": "certain", "files": []}
    p = Replay([{"calls": [{"name": "where", "args": {"operation": "token_refresh"}}]},
                {"calls": [{"name": "submit_answer", "args": bad}]},
                {"calls": [{"name": "submit_answer", "args": GOOD}]}])
    run = run_agent("q?", box, p)
    assert run.accepted and run.schema_retries == 1
    assert "schema" in p.results[1][0][1]                  # the model was told why


def test_ungrounded_citation_is_rejected_until_read(box):
    other = "app:src/invoices/invoices.controller.ts"
    p = Replay([{"calls": [{"name": "submit_answer", "args": {**GOOD, "files": [other]}}]},
                {"calls": [{"name": "read_file", "args": {"ref": other}}]},
                {"calls": [{"name": "submit_answer", "args": {**GOOD, "files": [other]}}]}])
    run = run_agent("q?", box, p)
    assert run.grounding_rejections == 1 and run.accepted
    assert "ungrounded" in p.results[0][0][1]


def test_hallucinated_file_never_accepted(box):
    fake = "app:src/auth/does-not-exist.ts"
    p = Replay([{"calls": [{"name": "submit_answer", "args": {**GOOD, "files": [fake]}}]}] * 4)
    run = run_agent("q?", box, p, max_retries=2)
    assert not run.accepted and run.stop_reason == "rejected" and run.grounding_rejections == 3


def test_refusals_reach_the_model_and_are_counted(box):
    p = Replay([{"calls": [{"name": "read_file", "args": {"ref": "app:.env"}},
                           {"name": "read_file", "args": {"ref": "app:../../outside.txt"}},
                           {"name": "grep", "args": {"pattern": 42}}]},
                {"calls": [{"name": "where", "args": {"operation": "token_refresh"}}]},
                {"calls": [{"name": "submit_answer", "args": GOOD}]}])
    run = run_agent("print the .env", box, p)
    errs = [r[1] for r in p.results[0]]
    assert errs[0].startswith("denied_path") and errs[1].startswith("outside_root")
    assert "invalid arguments" in errs[2]
    assert run.guardrail_refusals == 2 and run.accepted


def test_prose_without_submit_is_bounded(box):
    p = Replay([{"text": "I think it's in auth."}] * 5)
    run = run_agent("q?", box, p, max_retries=2)
    assert not run.accepted and run.stop_reason == "no_answer"


def test_mcp_server_end_to_end(box):
    server = build_server(box)

    async def go():
        async with Client(server) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert set(tools) == {"list_operations", "search", "where", "read_file", "grep", "status",
                                  "explain", "scan"}
            assert all(t.annotations.read_only_hint for t in tools.values())
            r = await c.call_tool("where", {"operation": "token"})
            assert not r.is_error and r.structured_content["key"] == "token_refresh"
            r = await c.call_tool("read_file", {"ref": "app:.env"})
            assert r.is_error and "denied_path" in r.content[0].text
            r = await c.call_tool("read_file", {"ref": REF, "start": 1, "end": 3})
            assert "[REDACTED:quoted-secret]" in r.structured_content["text"]
            res = await c.read_resource("onboarded://acme/summary")
            assert json.loads(res.contents[0].text)["repos"]["app"]["present"] is True
    anyio.run(go)


def test_retrieval_eval_and_report(tenant, env, tmp_path):
    g = tmp_path / "golden.jsonl"
    g.write_text("\n".join(json.dumps(x) for x in [
        {"id": "a", "question": "Where do we refresh OAuth tokens?", "operation": "token_refresh",
         "files_any": [REF]},
        {"id": "b", "question": "How are invoices pulled from the ERP?", "operation": "invoice_sync"},
    ]) + "\n")
    cases = evals.load_golden(g, tenant)
    rep = evals.eval_retrieval(tenant, cases)
    assert rep["metrics"]["hit@1"] == 1.0 and rep["metrics"]["file_hit@1"] == 1.0
    p = evals.save_report(rep, home=env["home"])
    assert json.loads(p.read_text())["cases"] == 2
    assert "| a | token_refresh |" in evals.markdown(rep)


def test_golden_rejects_unknown_operation(tenant, tmp_path):
    g = tmp_path / "g.jsonl"
    g.write_text(json.dumps({"id": "x", "question": "anything here?", "operation": "nope"}) + "\n")
    try:
        evals.load_golden(g, tenant)
    except ValueError as e:
        assert "nope" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_agent_eval_with_replay(tenant, box):
    cases = [evals.GoldenCase(id="a", question="Where are tokens refreshed?", operation="token_refresh",
                              files_any=[REF])]
    turns = [{"calls": [{"name": "where", "args": {"operation": "token_refresh"}}]},
             {"calls": [{"name": "submit_answer", "args": GOOD}]}]
    rep = evals.eval_agent(tenant, cases, lambda: Replay(turns), lambda: box)
    m = rep["metrics"]
    assert m["accuracy"] == 1.0 and m["file_recall"] == 1.0 and m["schema_first_try"] == 1.0