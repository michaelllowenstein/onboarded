"""
guardrails.py — what an agent may touch, and the record of what it did.

Every tool goes through a `Policy`, so the rules hold the same for an MCP client
(Claude Code, Cursor) as for onboarded's own agent loop:

  * read-only: no tool writes, executes or reaches the network;
  * confinement: a path is `repo:relative`; it is resolved (symlinks and `..`
    included) and must stay inside that repo's clone;
  * deny list: env files, keys and certificates are refused even inside a clone;
  * size limits: lines per read, bytes per file, hits per grep;
  * redaction: secrets are masked in everything returned, counted, never logged;
  * budget: a run stops after `max_tool_calls`;
  * audit: one JSON line per call in $OB_HOME/agent/audit-<tenant>.jsonl.

Stdlib only.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

class GuardrailError(Exception):
    """A refused call. `code` is stable and machine-readable; the message is for the model."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code

DEFAULT_DENY = (
    ".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "*.jks", "id_rsa*", "id_ed25519*",
    ".npmrc", ".pypirc", ".netrc", "*.kdbx", "secrets.*", "credentials*", ".pgpass",
)
DENY_DIRS = (".git", ".ssh", ".aws", ".azure", ".gnupg")
ALLOWED_ENV_EXAMPLES = (".env.example", ".env.sample", ".env.template", ".env.schema")

# name, pattern — ordered: the specific ones first so they win over the generic assignment rule
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple((n, re.compile(p)) for n, p in (
    ("private-key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ("aws-access-key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("github-token", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    ("slack-token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    ("anthropic-key", r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    ("openai-key", r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}"),
    ("google-api-key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("azure-conn-string", r"(?i)AccountKey=[A-Za-z0-9+/=]{20,}"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    ("url-credentials", r"(?<=://)[^/\s:@'\"]+:[^/\s@'\"]{6,}(?=@)"),
    ("quoted-secret", r"(?i)(?:password|passwd|secret|api_key|apikey|token)[\"']?\s{0,3}[:=]\s{0,3}[\"']"
                      r"(?P<s>[^\"'\s]{8,})[\"']"),
))


def redact(text: str) -> tuple[str, int]:
    """Mask every secret-looking span (only group `s` when a pattern has one). Returns (text, count)."""
    count = 0
    for name, rx in SECRET_PATTERNS:
        def _sub(m: re.Match[str], _n: str = name) -> str:
            nonlocal count
            count += 1
            tag = f"[REDACTED:{_n}]"
            if "s" in m.re.groupindex:
                a, b = m.span("s")
                return m.group(0)[: a - m.start()] + tag + m.group(0)[b - m.start():]
            return tag
        text = rx.sub(_sub, text)
    return text, count


@dataclass
class Policy:
    roots: dict[str, Path]                                    # repo key → clone root
    deny: tuple[str, ...] = DEFAULT_DENY
    max_read_lines: int = 400
    max_file_bytes: int = 1_000_000
    max_grep_hits: int = 50
    max_tool_calls: int = 25
    calls: int = field(default=0, init=False)

    # ── confinement ────────────────────────────────────────────────────────
    def split_ref(self, ref: str) -> tuple[str, str]:
        if not isinstance(ref, str) or ":" not in ref or "\x00" in ref:
            raise GuardrailError("bad_ref", f"expected repo:path, got {ref!r}")
        repo, rel = ref.split(":", 1)
        if repo not in self.roots:
            known = ", ".join(sorted(self.roots)) or "none"
            raise GuardrailError("unknown_repo", f"repo {repo!r} is not in this tenant (repos: {known})")
        while rel.startswith("./"):
            rel = rel[2:]
        return repo, rel

    def denied(self, rel: str) -> str | None:
        parts = PurePosixPath(rel).parts
        if any(p in DENY_DIRS for p in parts[:-1]):
            return next(p for p in parts if p in DENY_DIRS)
        name = parts[-1] if parts else rel
        if name in ALLOWED_ENV_EXAMPLES:
            return None
        return next((g for g in self.deny if fnmatch.fnmatch(name, g)), None)

    def confine(self, ref: str) -> tuple[str, str, Path]:
        """repo:path → (repo, normalised rel, absolute path inside the clone). Raises GuardrailError."""
        repo, rel = self.split_ref(ref)
        p = PurePosixPath(rel)
        if p.is_absolute() or rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel):
            raise GuardrailError("outside_root", "absolute paths are refused; use repo:relative/path")
        if ".." in p.parts:
            raise GuardrailError("outside_root", "'..' is refused; use a path inside the repo")
        hit = self.denied(rel)
        if hit:
            raise GuardrailError("denied_path", f"{rel} matches the deny list ({hit}); secrets are never read")
        root = self.roots[repo].resolve()
        full = (root / rel).resolve()
        if full != root and root not in full.parents:
            raise GuardrailError("outside_root", f"{rel} resolves outside the {repo} clone")
        return repo, (str(PurePosixPath(*p.parts)) if p.parts else ""), full

    # ── budget ─────────────────────────────────────────────────────────────
    def charge(self) -> None:
        self.calls += 1
        if self.calls > self.max_tool_calls:
            raise GuardrailError("budget_exceeded",
                                 f"tool budget of {self.max_tool_calls} calls used; answer with what you have")

    def reset(self) -> None:
        self.calls = 0


class AuditLog:
    """Append-only JSONL. Arguments are redacted; results are recorded by size only."""

    def __init__(self, path: Path | None):
        self.path = path
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    @classmethod
    def for_tenant(cls, slug: str, home: Path | None = None) -> "AuditLog":
        if os.environ.get("OB_AGENT_AUDIT", "1").lower() in {"0", "off", "false", "no"}:
            return cls(None)
        home = home or Path(os.environ.get("OB_HOME", Path.home() / ".onboarded")).expanduser()
        return cls(home / "agent" / f"audit-{slug}.jsonl")

    def record(self, *, tool: str, args: dict[str, Any], ok: bool, ms: float,
               error: str | None = None, size: int = 0, session: str = "") -> None:
        if not self.path:
            return
        safe_args, _ = redact(json.dumps(args, default=str, ensure_ascii=False))
        row = {"ts": round(time.time(), 3), "session": session, "tool": tool,
               "args": json.loads(safe_args), "ok": ok, "ms": round(ms, 1), "bytes": size}
        if error:
            row["error"] = error
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    def tail(self, n: int = 20) -> list[dict[str, Any]]:
        if not self.path or not self.path.is_file():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()[-n:]
        return [json.loads(x) for x in lines if x.strip()]