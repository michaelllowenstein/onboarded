"""
knowledge.py — a tenant's domain.json, its clones, and a search index over both.

Repo roots resolve exactly like the generated zsh maps (generate_adapters.py):
    $<config.repos[key].env>  →  ${<SLUG>_ROOT:-$OB_ROOT}/<default>
The instance env file (~/.onboarded/instances/<slug>.env, written by `obi use`)
is read as a fallback, so an MCP client that launches the server without your
shell environment still finds the clones. Real environment variables win.

Search is BM25 over one document per operation (key, label, every file path,
split into words), glossary entry and status. Deterministic, stdlib only, so
retrieval evals are reproducible without a model.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from onboarded_agent.models import (
    FileRef, GlossaryEntry, Operation, OperationSummary, SearchHit, StatusEntry,
)

ROLES = (("controllers", "controller"), ("services", "service"), ("js", "js"))   # file refs
NAMED = ("queues",)                                                                 # names, not files
STOP = frozenset("""a an and are as at be by can do does for from how i in is it its of on or
the this to we what when where which who why with you your our file files code
codebase live lives handled handle implemented logic""".split())


def find_repo_root(start: Path | None = None) -> Path:
    env = os.environ.get("OB_REPO_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    here = (start or Path(__file__)).resolve()
    for parent in [here, *here.parents]:
        if (parent / "nx.json").is_file() and (parent / "packages" / "core").is_dir():
            return parent
    cwd = Path.cwd().resolve()
    for parent in [cwd, *cwd.parents]:
        if (parent / "nx.json").is_file() and (parent / "packages" / "core").is_dir():
            return parent
    raise RuntimeError("Cannot locate the onboarded repo root (set OB_REPO_ROOT).")


def read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def tokenize(text: str) -> list[str]:
    words = re.split(r"[^A-Za-z0-9]+", _CAMEL.sub(" ", text))
    out = []
    for w in words:
        w = w.lower()
        if len(w) < 2 or w in STOP:
            continue
        for suf in ("ings", "ing", "ers", "ies", "ed", "es", "s"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                w = w[: -len(suf)] + ("y" if suf == "ies" else "")
                break
        if len(w) > 4 and w.endswith("e"):          # create / created / creates → creat
            w = w[:-1]
        out.append(w)
    return out


@dataclass
class _Doc:
    kind: str
    key: str
    label: str
    tokens: list[str]
    boost: list[str] = field(default_factory=list)        # key + label words count double


class Index:
    k1, b = 1.4, 0.6

    def __init__(self, docs: list[_Doc]):
        self.docs = docs
        self.tf = [Counter(d.tokens + d.boost * 2) for d in docs]
        self.len = [sum(c.values()) for c in self.tf]
        self.avg = (sum(self.len) / len(self.len)) if docs else 1.0
        df: Counter[str] = Counter()
        for c in self.tf:
            df.update(c.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 5, kinds: set[str] | None = None) -> list[SearchHit]:
        q = tokenize(query)
        scored = []
        for i, d in enumerate(self.docs):
            if kinds and d.kind not in kinds:
                continue
            s = 0.0
            for t in q:
                f = self.tf[i].get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (
                        f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
            if d.kind == "operation" and query.strip().lower().replace(" ", "_") == d.key:
                s += 10.0
            if s > 0:
                scored.append((s, i))
        scored.sort(key=lambda x: (-x[0], self.docs[x[1]].key))
        return [SearchHit(kind=self.docs[i].kind, key=self.docs[i].key, label=self.docs[i].label,
                          score=round(s, 3)) for s, i in scored[:k]]


class Tenant:
    """Read-only view of one tenant for agents."""

    def __init__(self, slug: str, domain: dict[str, Any], roots: dict[str, Path]):
        self.slug = slug
        self.domain = domain
        self.roots = roots
        self.brand = (domain.get("tenant") or {}).get("brand_name") or slug
        self.index = Index(self._docs())

    # ── loading ────────────────────────────────────────────────────────────
    @classmethod
    def load(cls, slug: str, repo_root: Path | None = None, env: dict[str, str] | None = None,
             home: Path | None = None) -> "Tenant":
        repo_root = repo_root or find_repo_root()
        f = repo_root / "packages" / "core" / "tenants" / slug / "domain" / "domain.json"
        if not f.is_file():
            have = sorted(p.name for p in (repo_root / "packages/core/tenants").iterdir()
                          if (p / "domain/domain.json").is_file())
            raise FileNotFoundError(f"no domain.json for tenant '{slug}' (tenants: {', '.join(have)})")
        domain = json.loads(f.read_text(encoding="utf-8"))
        home = home or Path(os.environ.get("OB_HOME", Path.home() / ".onboarded")).expanduser()
        merged = {**read_env_file(home / "instances" / f"{slug}.env"), **(env if env is not None else os.environ)}
        return cls(slug, domain, cls.resolve_roots(slug, domain, merged))

    @staticmethod
    def resolve_roots(slug: str, domain: dict[str, Any], env: dict[str, str]) -> dict[str, Path]:
        roots = {}
        base = env.get(f"{slug.upper()}_ROOT") or env.get("OB_ROOT") or str(Path.home())
        for key, cfg in ((domain.get("config") or {}).get("repos") or {}).items():
            path = env.get(cfg.get("env", "")) or str(Path(base) / cfg.get("default", key))
            roots[key] = Path(path).expanduser()
        return roots

    # ── index ──────────────────────────────────────────────────────────────
    def _docs(self) -> list[_Doc]:
        """One doc per operation, glossary term and status.

        Vocabulary lives in the domain, not in code: a glossary entry whose `see_also`
        names an operation key lends that operation its words ("gmail", "entra consent"),
        so a retrieval miss is fixed by editing domain.json — and the eval proves it.
        """
        ops = self.domain.get("operations") or {}
        gloss = self.domain.get("glossary") or {}
        lent: dict[str, list[str]] = {k: [] for k in ops}
        for gkey, g in gloss.items():
            for target in g.get("see_also") or []:
                if target in lent:
                    lent[target] += tokenize(f"{gkey} {g.get('label', '')} {g.get('definition', '')}")
        docs = []
        for key, op in ops.items():
            paths = " ".join(p for field_ in [f for f, _ in ROLES] + list(NAMED) for p in op.get(field_, []) or [])
            docs.append(_Doc("operation", key, op.get("label", key), tokenize(paths) + lent[key],
                             boost=tokenize(f"{key} {op.get('label', '')}")))
        for key, g in (self.domain.get("glossary") or {}).items():
            docs.append(_Doc("glossary", key, g.get("label", key), tokenize(g.get("definition", "")),
                             boost=tokenize(f"{key} {g.get('label', '')}")))
        for code, label in (self.domain.get("statuses") or {}).items():
            docs.append(_Doc("status", str(code), str(label), [], boost=tokenize(f"{code} {label}")))
        return docs

    # ── reads ──────────────────────────────────────────────────────────────
    def operations(self) -> list[OperationSummary]:
        return [OperationSummary(key=k, label=o.get("label", k),
                                 file_count=sum(len(o.get(f, []) or []) for f, _ in ROLES))
                for k, o in (self.domain.get("operations") or {}).items()]

    def match_operation(self, query: str) -> str | None:
        """Exact key, then unique prefix, then best search hit — like `onboarded where tok`."""
        ops = self.domain.get("operations") or {}
        q = query.strip().lower().replace(" ", "_").replace("-", "_")
        if q in ops:
            return q
        pref = [k for k in ops if k.startswith(q)]
        if len(pref) == 1:
            return pref[0]
        hits = self.index.search(query, k=1, kinds={"operation"})
        return hits[0].key if hits else None

    def file_exists(self, ref: str) -> bool:
        repo, _, rel = ref.partition(":")
        root = self.roots.get(repo)
        return bool(root and rel and (root / rel).is_file())

    def operation(self, key: str) -> Operation | None:
        op = (self.domain.get("operations") or {}).get(key)
        if op is None:
            return None
        files = [FileRef(ref=p, role=role, exists=self.file_exists(p)) # pyright: ignore[reportArgumentType]
                 for field_, role in ROLES for p in op.get(field_, []) or []]
        return Operation(key=key, label=op.get("label", key), files=files,
                         queues=list(op.get("queues") or []))

    def statuses(self) -> list[StatusEntry]:
        return [StatusEntry(code=str(c), label=str(v)) for c, v in (self.domain.get("statuses") or {}).items()]

    def glossary(self, key: str) -> GlossaryEntry | None:
        g = (self.domain.get("glossary") or {}).get(key)
        if g is None:
            return None
        return GlossaryEntry(key=key, label=g.get("label", key), definition=g.get("definition", ""),
                             see_also=list(g.get("see_also") or []))

    def scan_rules(self) -> dict[str, dict[str, Any]]:
        return self.domain.get("scan_rules") or {}