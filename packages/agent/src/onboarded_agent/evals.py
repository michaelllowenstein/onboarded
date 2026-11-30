"""
evals.py — golden-set evaluation for retrieval and for the agent.

Golden set: packages/core/tenants/<slug>/evals/golden.jsonl, one case per line:

    {"id": "refresh-1", "question": "Where are Microsoft tokens refreshed?",
     "operation": "token_refresh",
     "files_any": ["twenty:packages/.../microsoft-api-refresh-tokens.service.ts"],
     "tags": ["auth"]}

Two modes:

  retrieval  deterministic, no model, milliseconds. Ranks operations with the same
             BM25 index the `search` tool uses. Metrics: hit@1, hit@3, MRR, and
             whether `where(top-1)` contains an expected file. Good as a CI gate.
  agent      runs `run_agent` per case with a real provider. Metrics: operation
             accuracy, file recall (≥1 expected file cited), grounded answers,
             first-try schema validity, guardrail refusals, tool calls, tokens,
             p50/p95 latency.

Both write a JSON report to $OB_HOME/agent/evals/ and print a Markdown table.
`--min-hit1` / `--min-accuracy` turn a run into a pass/fail gate (exit 1 below).
"""

from __future__ import annotations

import json
import os
import statistics
import time
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field

from onboarded_agent.agent import run_agent
from onboarded_agent.knowledge import Tenant
from onboarded_agent.llm import Provider
from onboarded_agent.tools import Toolbox


class GoldenCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    question: str = Field(min_length=5)
    operation: str | None = None
    files_any: list[str] = []
    tags: list[str] = []


def golden_path(repo_root: Path, slug: str) -> Path:
    return repo_root / "packages" / "core" / "tenants" / slug / "evals" / "golden.jsonl"


def load_golden(path: Path, tenant: Tenant | None = None) -> list[GoldenCase]:
    if not path.is_file():
        raise FileNotFoundError(f"no golden set at {path}")
    cases, ids = [], set()
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        c = GoldenCase.model_validate_json(line)
        if c.id in ids:
            raise ValueError(f"{path}:{n}: duplicate id {c.id}")
        ids.add(c.id)
        if tenant and c.operation and c.operation not in (tenant.domain.get("operations") or {}):
            raise ValueError(f"{path}:{n}: operation {c.operation!r} is not in tenant {tenant.slug}")
        cases.append(c)
    return cases


def _pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))], 3)


def eval_retrieval(tenant: Tenant, cases: list[GoldenCase]) -> dict[str, Any]:
    rows, lat = [], []
    for c in cases:
        t0 = time.perf_counter()
        hits = tenant.index.search(c.question, k=3, kinds={"operation"})
        lat.append((time.perf_counter() - t0) * 1000)
        keys = [h.key for h in hits]
        rank = keys.index(c.operation) + 1 if c.operation in keys else None
        top = tenant.operation(keys[0]) if keys else None
        files = {f.ref for f in top.files} if top else set()
        rows.append({"id": c.id, "expected": c.operation, "got": keys, "rank": rank,
                     "file_hit": bool(set(c.files_any) & files) if c.files_any else None})
    n = len(rows) or 1
    fh = [r["file_hit"] for r in rows if r["file_hit"] is not None]
    return {"mode": "retrieval", "tenant": tenant.slug, "cases": len(rows), "rows": rows, "metrics": {
        "hit@1": round(sum(r["rank"] == 1 for r in rows) / n, 3),
        "hit@3": round(sum(r["rank"] is not None for r in rows) / n, 3),
        "mrr": round(sum(1 / r["rank"] for r in rows if r["rank"]) / n, 3),
        "file_hit@1": round(sum(fh) / len(fh), 3) if fh else None,
        "p50_ms": _pct(lat, .5), "p95_ms": _pct(lat, .95)}}


def eval_agent(tenant: Tenant, cases: list[GoldenCase], make_provider: Callable[[], Provider],
               make_box: Callable[[], Toolbox], max_steps: int = 10,
               progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    rows = []
    for c in cases:
        box = make_box()
        run = run_agent(c.question, box, make_provider(), max_steps=max_steps)
        a = run.answer or {}
        cited = set(a.get("files") or [])
        rows.append({
            "id": c.id, "accepted": run.accepted, "stop": run.stop_reason,
            "op_ok": (a.get("operation") == c.operation) if c.operation else None,
            "file_recall": bool(cited & set(c.files_any)) if c.files_any else None,
            "grounded": run.accepted, "schema_first_try": run.schema_retries == 0,
            "tool_calls": len(run.tool_calls), "refusals": run.guardrail_refusals,
            "tokens": run.input_tokens + run.output_tokens, "latency_s": run.latency_s,
            "confidence": a.get("confidence"),
        })
        if progress:
            progress(f"{c.id}: {run.stop_reason} op={'✔' if rows[-1]['op_ok'] else '✖'} "
                     f"calls={len(run.tool_calls)} {run.latency_s}s")
    n = len(rows) or 1

    def rate(key: str) -> float | None:
        vals = [r[key] for r in rows if r[key] is not None]
        return round(sum(bool(v) for v in vals) / len(vals), 3) if vals else None

    lat = [r["latency_s"] for r in rows]
    return {"mode": "agent", "tenant": tenant.slug, "cases": len(rows), "rows": rows, "metrics": {
        "accuracy": rate("op_ok"), "file_recall": rate("file_recall"), "grounded": rate("grounded"),
        "schema_first_try": rate("schema_first_try"),
        "mean_tool_calls": round(statistics.mean(r["tool_calls"] for r in rows), 2) if rows else 0,
        "refusals": sum(r["refusals"] for r in rows),
        "tokens": sum(r["tokens"] for r in rows),
        "p50_s": _pct(lat, .5), "p95_s": _pct(lat, .95), "n": n}}


def save_report(report: dict[str, Any], home: Path | None = None) -> Path:
    home = home or Path(os.environ.get("OB_HOME", Path.home() / ".onboarded")).expanduser()
    d = home / "agent" / "evals"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{report['tenant']}-{report['mode']}-{time.strftime('%Y%m%dT%H%M%S')}.json"
    p.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return p


def _mark(v: bool | None) -> str:
    return "-" if v is None else ("✔" if v else "✖")


def markdown(report: dict[str, Any]) -> str:
    m = report["metrics"]
    head = f"{report['mode']} eval · {report['tenant']} · {report['cases']} cases"
    metrics = "  ".join(f"{k}={v}" for k, v in m.items() if k != "n")
    lines = [head, metrics, ""]
    if report["mode"] == "retrieval":
        lines += ["| case | expected | top-3 | rank | file@1 |", "|---|---|---|---|---|"]
        for r in report["rows"]:
            lines.append(f"| {r['id']} | {r['expected']} | {', '.join(r['got'])} | {r['rank'] or '✖'} | "
                         f"{_mark(r['file_hit'])} |")
    else:
        lines += ["| case | stop | op | files | calls | refusals | s |", "|---|---|---|---|---|---|---|"]
        for r in report["rows"]:
            lines.append(f"| {r['id']} | {r['stop']} | {_mark(r['op_ok'])} | {_mark(r['file_recall'])} | "
                         f"{r['tool_calls']} | {r['refusals']} | {r['latency_s']} |")
    return "\n".join(lines)