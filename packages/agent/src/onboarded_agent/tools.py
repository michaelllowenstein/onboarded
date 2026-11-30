"""
tools.py — the read-only toolbox shared by the MCP server and the agent loop.

Each public method is one tool. All of them go through `_call`, which charges
the budget, times the call, writes the audit line and turns failures into a
`GuardrailError` with a stable code — so an MCP client and onboarded's own agent
see the same refusals for the same inputs.

`seen` collects every repo:path a tool has returned in this session. The agent
loop uses it as the grounding check: an answer may only cite files a tool
actually showed the model.
"""

from __future__ import annotations

import fnmatch
import json
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Callable, TypeVar

from pydantic import BaseModel

from onboarded_agent.guardrails import AuditLog, GuardrailError, Policy, redact
from onboarded_agent.knowledge import Tenant
from onboarded_agent.models import (
    FileSlice, GlossaryEntry, GrepHit, GrepResult, Operation, OperationSummary, ScanFinding,
    SearchHit, StatusEntry,
)

T = TypeVar("T")
SKIP_DIRS = {".git", "node_modules", "dist", "build", ".venv", "__pycache__", ".nx", "bin", "obj"}


class Toolbox:
    def __init__(self, tenant: Tenant, policy: Policy | None = None, audit: AuditLog | None = None,
                 session: str | None = None):
        self.tenant = tenant
        self.policy = policy or Policy(roots=dict(tenant.roots))
        self.audit = audit or AuditLog(None)
        self.session = session or uuid.uuid4().hex[:8]
        self.seen: set[str] = set()

    # ── plumbing ───────────────────────────────────────────────────────────
    def _call(self, tool: str, args: dict[str, Any], fn: Callable[[], T]) -> T:
        t0 = time.perf_counter()
        try:
            self.policy.charge()
            out = fn()
        except GuardrailError as e:
            self.audit.record(tool=tool, args=args, ok=False, ms=(time.perf_counter() - t0) * 1000,
                              error=e.code, session=self.session)
            raise
        except (OSError, ValueError, re.error) as e:
            err = GuardrailError("tool_error", f"{type(e).__name__}: {e}")
            self.audit.record(tool=tool, args=args, ok=False, ms=(time.perf_counter() - t0) * 1000,
                              error=err.code, session=self.session)
            raise err from e
        self.audit.record(tool=tool, args=args, ok=True, ms=(time.perf_counter() - t0) * 1000,
                          size=len(_dump(out)), session=self.session)
        return out

    def _see(self, refs: list[str]) -> None:
        self.seen.update(refs)

    # ── domain tools ───────────────────────────────────────────────────────
    def list_operations(self) -> list[OperationSummary]:
        return self._call("list_operations", {}, self.tenant.operations)

    def search(self, query: str, k: int = 5) -> list[SearchHit]:
        def run() -> list[SearchHit]:
            if not query.strip():
                raise GuardrailError("bad_input", "query is empty")
            return self.tenant.index.search(query, k=max(1, min(k, 20)))
        return self._call("search", {"query": query, "k": k}, run)

    def where(self, operation: str) -> Operation:
        def run() -> Operation:
            key = self.tenant.match_operation(operation)
            op = self.tenant.operation(key) if key else None
            if op is None:
                raise GuardrailError("not_found", f"no operation matches {operation!r}; try search or list_operations")
            self._see([f.ref for f in op.files])
            return op
        return self._call("where", {"operation": operation}, run)

    def status(self, code: str | None = None) -> list[StatusEntry]:
        def run() -> list[StatusEntry]:
            items = self.tenant.statuses()
            if code is None:
                return items
            hit = [s for s in items if s.code.lower() == str(code).lower()]
            if not hit:
                raise GuardrailError("not_found", f"status {code!r} not found ({len(items)} statuses)")
            return hit
        return self._call("status", {"code": code}, run)

    def explain(self, term: str) -> GlossaryEntry:
        def run() -> GlossaryEntry:
            key = term.strip().lower().replace(" ", "_")
            g = self.tenant.glossary(key)
            if g is None:
                hits = self.tenant.index.search(term, k=1, kinds={"glossary"})
                g = self.tenant.glossary(hits[0].key) if hits else None
            if g is None:
                raise GuardrailError("not_found", f"no glossary term matches {term!r}")
            return g
        return self._call("explain", {"term": term}, run)

    # ── repository tools (confined) ────────────────────────────────────────
    def read_file(self, ref: str, start: int = 1, end: int | None = None) -> FileSlice:
        def run() -> FileSlice:
            repo, rel, full = self.policy.confine(ref)
            if not full.is_file():
                raise GuardrailError("not_found", f"{ref} does not exist in the clone")
            if full.stat().st_size > self.policy.max_file_bytes:
                raise GuardrailError("too_large", f"{ref} is over {self.policy.max_file_bytes} bytes; use grep")
            lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
            s = max(1, int(start))
            e = min(len(lines), int(end) if end else s + self.policy.max_read_lines - 1)
            truncated = e - s + 1 > self.policy.max_read_lines
            if truncated:
                e = s + self.policy.max_read_lines - 1
            body = "\n".join(f"{n:>5}  {lines[n - 1]}" for n in range(s, e + 1)) if lines else ""
            body, n_red = redact(body)
            norm = f"{repo}:{rel}"
            self._see([norm])
            return FileSlice(ref=norm, start=s, end=max(s, e), total_lines=len(lines), text=body,
                             redactions=n_red, truncated=truncated or e < len(lines))
        return self._call("read_file", {"ref": ref, "start": start, "end": end}, run)

    def grep(self, pattern: str, repo: str | None = None, glob: str | None = None,
             fixed: bool = True) -> GrepResult:
        def run() -> GrepResult:
            if not pattern or len(pattern) > 200:
                raise GuardrailError("bad_input", "pattern must be 1-200 characters")
            if not fixed:
                re.compile(pattern)
            repos = [repo] if repo else sorted(self.policy.roots)
            hits: list[GrepHit] = []
            truncated = False
            for r in repos:
                if r not in self.policy.roots:
                    raise GuardrailError("unknown_repo", f"repo {r!r} is not in this tenant")
                root = self.policy.roots[r]
                if not root.is_dir():
                    continue
                for rel, line, text in _search(root, pattern, glob, fixed):
                    if self.policy.denied(rel):
                        continue
                    if len(hits) >= self.policy.max_grep_hits:
                        truncated = True
                        break
                    text, _ = redact(text.strip()[:240])
                    hits.append(GrepHit(ref=f"{r}:{rel}", line=line, text=text))
            self._see(sorted({h.ref for h in hits}))
            return GrepResult(pattern=pattern, hits=hits, truncated=truncated)
        return self._call("grep", {"pattern": pattern, "repo": repo, "glob": glob, "fixed": fixed}, run)

    def scan(self, rule: str, ref: str) -> list[ScanFinding]:
        def run() -> list[ScanFinding]:
            rules = self.tenant.scan_rules()
            if rule not in rules:
                raise GuardrailError("not_found", f"scan rule {rule!r} not found ({', '.join(sorted(rules))})")
            spec = rules[rule]
            rx = re.compile(spec["pattern"])
            repo, rel, full = self.policy.confine(ref)
            files = [full] if full.is_file() else sorted(
                p for p in full.rglob("*") if p.is_file() and not (set(p.relative_to(full).parts) & SKIP_DIRS))
            root = self.policy.roots[repo].resolve()
            out: list[ScanFinding] = []
            for f in files[:5000]:
                real = f.resolve()
                if real != root and root not in real.parents:      # symlink leading out of the clone
                    continue
                frel = str(real.relative_to(root))
                scope = spec.get("scope") or []
                if scope and not any(fnmatch.fnmatch(f.name, g) for g in scope):
                    continue
                if any(_glob(frel, g) for g in spec.get("exclude") or []) or self.policy.denied(frel):
                    continue
                if f.stat().st_size > self.policy.max_file_bytes:
                    continue
                for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    m = rx.search(line)
                    if m:
                        match, _ = redact(m.group(0)[:120])
                        out.append(ScanFinding(rule=rule, severity=spec.get("severity", "info"),
                                               ref=f"{repo}:{frel}", line=n, match=match))
                        if len(out) >= 200:
                            return out
            return out
        return self._call("scan", {"rule": rule, "ref": ref}, run)


# ── helpers ────────────────────────────────────────────────────────────────
def _dump(obj: Any) -> str:
    if isinstance(obj, BaseModel):
        return obj.model_dump_json()
    if isinstance(obj, list):
        return json.dumps([o.model_dump() if isinstance(o, BaseModel) else o for o in obj])
    return json.dumps(obj, default=str)


def _glob(rel: str, pattern: str) -> bool:
    """`**/x/**` matches a whole path segment x (not `unit_x`), like the API scanner."""
    rx = re.escape(pattern).replace(r"\*\*/", "(?:.*/)?").replace(r"/\*\*", "(?:/.*)?")
    rx = rx.replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
    return re.fullmatch(rx, rel) is not None


def _search(root: Path, pattern: str, glob: str | None, fixed: bool):
    rg = shutil.which("rg")
    if rg:
        cmd = [rg, "--no-heading", "--line-number", "--color=never", "--max-count=20",
               "--max-filesize=1M", "--no-messages"]
        if fixed:
            cmd.append("--fixed-strings")
        if glob:
            cmd += ["--glob", glob]
        cmd += ["--", pattern, "."]
        p = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=30)
        for line in p.stdout.splitlines():
            parts = line.split(":", 2)
            if len(parts) == 3 and parts[1].isdigit():
                yield parts[0].removeprefix("./"), int(parts[1]), parts[2]
        return
    rx = re.compile(re.escape(pattern) if fixed else pattern)
    real_root = root.resolve()
    for f in sorted(root.rglob("*")):
        rel_parts = f.relative_to(root).parts
        if f.is_symlink() or not f.is_file() or set(rel_parts) & SKIP_DIRS or f.stat().st_size > 1_000_000:
            continue                                  # like rg: never follow symlinks
        if real_root not in f.resolve().parents:
            continue
        rel = str(PurePosixPath(*rel_parts))
        if glob and not fnmatch.fnmatch(f.name, glob) and not fnmatch.fnmatch(rel, glob):
            continue
        try:
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if rx.search(line):
                    yield rel, n, line
        except (UnicodeDecodeError, OSError):
            continue