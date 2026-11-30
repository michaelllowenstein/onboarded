"""
ob-agent — onboarded's domain map for AI agents.

    ob-agent tools   --tenant T                      tool list + JSON schemas
    ob-agent search  --tenant T "question"           ranked operations / terms (no model)
    ob-agent serve   --tenant T                      MCP server on stdio
    ob-agent ask     --tenant T "question" [--provider anthropic|azure|openai|ollama|replay]
    ob-agent eval    --tenant T [--mode retrieval|agent] [--min-hit1 0.8] [--min-accuracy 0.8]
    ob-agent audit   --tenant T [--tail 20]

Tenant defaults to $OB_TENANT (set by `obuse`). Exit codes: 0 ok · 1 gate failed or no
accepted answer · 2 usage / setup error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from onboarded_agent import __version__


def _tenant(a: argparse.Namespace):
    from onboarded_agent.knowledge import Tenant
    slug = a.tenant or os.environ.get("OB_TENANT")
    if not slug:
        raise SystemExit("ob-agent: pass --tenant or run `obuse <slug>` first")
    return Tenant.load(slug)


def _box(t, budget: int, audit: bool = True):
    from onboarded_agent.guardrails import AuditLog, Policy
    from onboarded_agent.tools import Toolbox
    return Toolbox(t, Policy(roots=dict(t.roots), max_tool_calls=budget),
                   AuditLog.for_tenant(t.slug) if audit else AuditLog(None))


def _out(obj: Any, as_json: bool, human: str) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str) if as_json else human)


def cmd_tools(a) -> int:
    from onboarded_agent.agent import SUBMIT, tool_table
    t = _tenant(a)
    specs = [s for s, _, _ in tool_table(_box(t, 1, audit=False)).values()] + [SUBMIT]
    _out([s.__dict__ for s in specs], a.json,
         "\n".join(f"{s.name:<16} {s.description}" for s in specs))
    return 0


def cmd_search(a) -> int:
    t = _tenant(a)
    hits = t.index.search(" ".join(a.query), k=a.k)
    _out([h.model_dump() for h in hits], a.json,
         "\n".join(f"{h.score:>7.2f}  {h.kind:<9} {h.key:<22} {h.label}" for h in hits) or "no matches")
    return 0 if hits else 1


def cmd_serve(a) -> int:
    from onboarded_agent.server import build_server
    t = _tenant(a)
    missing = [k for k, p in t.roots.items() if not p.is_dir()]
    if missing:
        print(f"ob-agent: clones missing for {missing}; repository tools will return not_found "
              f"(run: obi clone {t.slug})", file=sys.stderr)
    build_server(_box(t, a.budget)).run("stdio")
    return 0


def cmd_ask(a) -> int:
    from onboarded_agent.agent import run_agent
    from onboarded_agent.llm import ProviderError, make_provider
    t = _tenant(a)
    try:
        provider = make_provider(a.provider, a.model, a.script)
    except ProviderError as e:
        print(f"ob-agent: {e}", file=sys.stderr)
        return 2

    def show(kind: str, d: dict) -> None:
        if a.json or a.quiet:
            return
        if kind == "tool":
            args = ", ".join(f"{k}={v!r}" for k, v in d["args"].items())
            print(f"  → {d['name']}({args})" + ("   ✖ refused" if d["error"] else ""), file=sys.stderr)
        elif kind == "submit":
            print("  ✔ answer accepted" if d["ok"] else f"  ✖ {d['detail'][:160]}", file=sys.stderr)

    run = run_agent(" ".join(a.question), _box(t, a.budget), provider, max_steps=a.max_steps, on_event=show)
    if a.json:
        print(json.dumps(run.to_dict(), indent=2, ensure_ascii=False))
    elif run.answer and run.accepted:
        ans = run.answer
        print(f"\n{ans['answer']}\n")
        if ans.get("operation"):
            print(f"operation  {ans['operation']}")
        for f in ans["files"]:
            print(f"file       {f}")
        print(f"confidence {ans['confidence']}   ·   {len(run.tool_calls)} tool calls, "
              f"{run.input_tokens + run.output_tokens} tokens, {run.latency_s}s, {run.provider}/{run.model}")
    else:
        print(f"no accepted answer ({run.stop_reason})", file=sys.stderr)
    return 0 if run.accepted else 1


def cmd_eval(a) -> int:
    from onboarded_agent import evals
    from onboarded_agent.knowledge import find_repo_root
    from onboarded_agent.llm import ProviderError, make_provider
    t = _tenant(a)
    path = a.golden or evals.golden_path(find_repo_root(), t.slug)
    cases = evals.load_golden(Path(path), t)
    if a.limit:
        cases = cases[: a.limit]
    if a.mode == "retrieval":
        rep = evals.eval_retrieval(t, cases)
    else:
        try:
            make_provider(a.provider, a.model, a.script)
        except ProviderError as e:
            print(f"ob-agent: {e}", file=sys.stderr)
            return 2
        rep = evals.eval_agent(t, cases, lambda: make_provider(a.provider, a.model, a.script),
                               lambda: _box(t, a.budget), max_steps=a.max_steps,
                               progress=None if a.json else (lambda s: print("  " + s, file=sys.stderr)))
    saved = evals.save_report(rep)
    m = rep["metrics"]
    failed = []
    if a.min_hit1 is not None and a.mode == "retrieval" and m["hit@1"] < a.min_hit1:
        failed.append(f"hit@1 {m['hit@1']} < {a.min_hit1}")
    if a.min_accuracy is not None and a.mode == "agent" and (m["accuracy"] or 0) < a.min_accuracy:
        failed.append(f"accuracy {m['accuracy']} < {a.min_accuracy}")
    if a.json:
        print(json.dumps({**rep, "report": str(saved), "gate_failures": failed}, indent=2, ensure_ascii=False))
    else:
        print(evals.markdown(rep))
        print(f"\nreport → {saved}")
        print("GATE FAIL: " + "; ".join(failed) if failed else "gate: pass")
    return 1 if failed else 0


def cmd_audit(a) -> int:
    from onboarded_agent.guardrails import AuditLog
    t = _tenant(a)
    rows = AuditLog.for_tenant(t.slug).tail(a.tail)
    _out(rows, a.json, "\n".join(
        f"{r['session']}  {r['tool']:<15} {'ok ' if r['ok'] else 'ERR'} {r.get('error', ''):<16} "
        f"{r['ms']:>7.1f} ms  {json.dumps(r['args'], ensure_ascii=False)[:90]}" for r in rows) or "no audit entries")
    return 0


def main(argv: list[str] | None = None) -> int:
    from onboarded_agent.llm import PROVIDERS
    ap = argparse.ArgumentParser(prog="ob-agent", description=__doc__.split("\n\n")[0].strip())
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, budget: int = 25):
        p.add_argument("--tenant", help="tenant slug (default $OB_TENANT)")
        p.add_argument("--json", action="store_true")
        p.add_argument("--budget", type=int, default=budget, help="max tool calls per run")

    def model_opts(p):
        p.add_argument("--provider", choices=PROVIDERS, default=os.environ.get("OB_AGENT_PROVIDER", "anthropic"))
        p.add_argument("--model", help="model / deployment (default per provider, or $OB_AGENT_MODEL)")
        p.add_argument("--script", help="turns file for --provider replay")
        p.add_argument("--max-steps", type=int, default=10)

    p = sub.add_parser("tools", help="tool list and schemas")
    common(p)
    p.set_defaults(fn=cmd_tools)

    p = sub.add_parser("search", help="rank operations for a question (no model)")
    common(p)
    p.add_argument("query", nargs="+")
    p.add_argument("-k", type=int, default=5)
    p.set_defaults(fn=cmd_search)

    p = sub.add_parser("serve", help="MCP server on stdio")
    common(p, budget=10_000)
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("ask", help="answer a question with the guarded agent loop")
    common(p)
    model_opts(p)
    p.add_argument("question", nargs="+")
    p.add_argument("-q", "--quiet", action="store_true")
    p.set_defaults(fn=cmd_ask)

    p = sub.add_parser("eval", help="golden-set evals")
    common(p)
    model_opts(p)
    p.add_argument("--mode", choices=("retrieval", "agent"), default="retrieval")
    p.add_argument("--golden", help="golden.jsonl (default: the tenant's evals/golden.jsonl)")
    p.add_argument("--limit", type=int)
    p.add_argument("--min-hit1", type=float)
    p.add_argument("--min-accuracy", type=float)
    p.set_defaults(fn=cmd_eval)

    p = sub.add_parser("audit", help="recent tool calls")
    common(p)
    p.add_argument("--tail", type=int, default=20)
    p.set_defaults(fn=cmd_audit)

    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except (FileNotFoundError, ValueError, RuntimeError) as e:
        print(f"ob-agent: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())