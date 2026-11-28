#!/usr/bin/env python3
"""
derive_domain.py — draft a tenant domain.json from the code of an instance's repos.

    python3 packages/core/scripts/derive_domain.py <slug> [--dry-run] [--max-ops N]
    python3 packages/core/scripts/derive_domain.py <slug> --repo-dir KEY=PATH ...

This automates the *first pass* of docs/development/derivation.md so an unknown
repository is navigable within a minute (live demos, first look at a codebase).
It is static heuristics, not understanding: every label says "draft", and the
report (instances/<slug>/DERIVATION.md) lists what was inferred from where.
The interview-driven steps of derivation.md still apply before real use.

What it infers, per detected stack (.NET, Java/Kotlin, TS/JS, Python, Go, Ruby, PHP):
  operations   one per feature key that has an HTTP entry point (controller / router /
               handler / view), with the services and frontend files sharing that key
  statuses     members of the largest *Status* enum found (C#, Java, TS, Python, Go, Ruby)
  glossary     one draft term per operation; glossary_xrefs give `where` a code path
  scan_rules   the generic rules with scopes widened to the detected languages,
               plus small stack packs (debug prints, eval, debugger statements, …)
  terminology  neutral wording (the generic tenant's is insurance-flavoured)

It keeps tenant identity, config.repos and db_schema from the existing domain.json
(written by `obi new`). Stdlib only. Exit: 0 written · 1 nothing derivable · 2 usage.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
TENANTS = REPO_ROOT / "packages" / "core" / "tenants"

SKIP_DIRS = {".git", "node_modules", "bin", "obj", "dist", "build", "target", "vendor", ".venv",
             "venv", "__pycache__", ".next", ".nuxt", "coverage", ".idea", ".vscode", ".gradle",
             "out", "tmp", "log", "logs", ".terraform", "packages_cache"}
TEST_PARTS = {"test", "tests", "spec", "specs", "__tests__", "testing", "e2e", "fixtures", "testdata"}
MAX_FILES = 30_000
MAX_BYTES = 400_000

# Noise keys that are framework plumbing, not business features.
NOISE = {"", "app", "base", "main", "index", "home", "health", "healthcheck", "error", "errors",
         "default", "root", "api", "v1", "v2", "init", "util", "utils", "helper", "helpers",
         "common", "core", "shared", "abstract", "generic", "application", "server", "web",
         "router", "routes", "route", "urls", "views", "view", "controllers", "handlers",
         "services", "service", "ping", "status", "swagger", "openapi", "docs", "static", "config",
         "program", "startup", "extension", "extensions", "endpoint_extension", "service_default",
         "app_host", "apphost"}
SUFFIXES = ("controller", "controllers", "service", "services", "serviceimpl", "impl", "handler",
            "handlers", "resource", "resources", "router", "routes", "route", "endpoint",
            "endpoints", "view", "views", "viewset", "api", "repository", "manager", "component",
            "page", "screen", "container", "module", "facade")


# ── key normalisation ────────────────────────────────────────────────────────

def snake(name: str) -> str:
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        return word[:-1]
    return word


def feature_key(stem: str) -> str:
    """'OrderItemsController' / 'order_items_service' / 'orders.controller' → 'order_item'."""
    s = snake(stem.split(".")[0])
    s = re.sub(r"^(i_)(?=[a-z])", "", s) if re.match(r"^i_[a-z]", s) else s   # IOrderService → order
    parts = [p for p in s.split("_") if p]
    while parts and parts[-1] in SUFFIXES:
        parts.pop()
    while parts and parts[0] in ("api", "http", "rest", "web"):
        parts.pop(0)
    if not parts:
        return ""
    parts[-1] = singular(parts[-1])
    key = "_".join(parts)
    return "" if key in NOISE else key[:48]


def humanize(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


# ── repository scan ──────────────────────────────────────────────────────────

@dataclass
class Repo:
    key: str
    root: Path
    files: list[Path] = field(default_factory=list)
    stacks: Counter = field(default_factory=Counter)


LANG = {".cs": "dotnet", ".java": "java", ".kt": "java", ".ts": "ts", ".tsx": "ts", ".js": "js",
        ".jsx": "js", ".mjs": "js", ".vue": "js", ".svelte": "js", ".py": "python", ".go": "go",
        ".rb": "ruby", ".php": "php"}
MARKERS = {"dotnet": ("*.csproj", "*.sln"), "java": ("pom.xml", "build.gradle", "build.gradle.kts"),
           "js": ("package.json",), "python": ("pyproject.toml", "requirements.txt", "setup.py", "manage.py"),
           "go": ("go.mod",), "ruby": ("Gemfile",), "php": ("composer.json",)}


def is_test(rel: Path) -> bool:
    parts = {p.lower() for p in rel.parts[:-1]}
    name = rel.name.lower()
    return bool(parts & TEST_PARTS) or name.startswith("test_") or re.search(
        r"(_test\.go|\.test\.[jt]sx?|\.spec\.[jt]sx?|tests?\.(cs|java|kt|py|rb|php)|_spec\.rb)$", name) is not None


def walk(repo: Repo) -> None:
    for dirpath, dirnames, filenames in os.walk(repo.root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            p = Path(dirpath) / fn
            ext = p.suffix.lower()
            if ext in LANG:
                repo.files.append(p)
                repo.stacks["ts" if LANG[ext] == "ts" else LANG[ext]] += 1
            if len(repo.files) >= MAX_FILES:
                return


def read(p: Path) -> str:
    try:
        if p.stat().st_size > MAX_BYTES:
            return ""
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


ROUTE_PATTERNS = {
    "python": re.compile(r"@(?:\w+\.)?(?:router|app|bp|blueprint|api)\.(?:get|post|put|patch|delete|route|api_route)\(|APIRouter\(|Blueprint\(|class \w+\((?:\w+\.)?(?:APIView|ViewSet|ModelViewSet|GenericAPIView)"),
    "js": re.compile(r"\b(?:router|app|server)\.(?:get|post|put|patch|delete|use)\(\s*['\"`/]|@(?:Controller|Get|Post|Put|Patch|Delete)\("),
    "go": re.compile(r"\b(?:HandleFunc|Handle)\(|\.(?:GET|POST|PUT|PATCH|DELETE|Group)\(\s*\"|\bhttp\.HandlerFunc\b"),
    "java": re.compile(r"@(?:Rest)?Controller\b|@(?:Get|Post|Put|Delete|Request)Mapping\b|@Path\("),
    "dotnet": re.compile(r"\[(?:Api)?Controller\]|:\s*(?:Controller|ControllerBase)\b|\.Map(?:Get|Post|Put|Delete|Group)\("),
    "php": re.compile(r"extends\s+Controller\b|Route::(?:get|post|put|patch|delete)\("),
    "ruby": re.compile(r"<\s*(?:Application|Api::\w+|Base)?Controller\b|ActionController::"),
}
STATUS_ENUMS = [
    ("dotnet", re.compile(r"enum\s+(\w*Status\w*)\s*(?::\s*\w+\s*)?\{([^}]*)\}", re.S)),
    ("java", re.compile(r"enum\s+(\w*Status\w*)\s*(?:implements[^{]*)?\{([^;}]*)", re.S)),
    ("ts", re.compile(r"enum\s+(\w*Status\w*)\s*\{([^}]*)\}", re.S)),
    ("python", re.compile(r"class\s+(\w*Status\w*)\((?:str,\s*|int,\s*)?(?:\w+\.)?(?:Enum|IntEnum|StrEnum|TextChoices|IntegerChoices)\):\n((?:[ \t]+.*\n?)+)")),
    ("ruby", re.compile(r"enum\s+:?(status|state)\w*:?\s*,?\s*\{([^}]*)\}")),
    ("go", re.compile(r"type\s+(\w*Status\w*)\s+(?:int|string|uint8|int32)\b[\s\S]{0,40}?const\s*\(([^)]*)\)")),
]


@dataclass
class Feature:
    controllers: list[str] = field(default_factory=list)
    services: list[str] = field(default_factory=list)
    js: list[str] = field(default_factory=list)
    repos: set = field(default_factory=set)


def classify(repo: Repo, p: Path, text: str) -> tuple[str, str] | None:
    """→ (role, key) where role ∈ controller | service | frontend."""
    rel = p.relative_to(repo.root)
    if is_test(rel):
        return None
    lang = LANG[p.suffix.lower()]
    name, stem = p.name, p.stem
    lower_parts = [x.lower() for x in rel.parts[:-1]]
    parent = rel.parent.name

    # entry points
    if re.search(r"Controller\.(cs|java|kt|php)$", name) or name.endswith(("_controller.rb", ".controller.ts", ".controller.js")):
        return "controller", feature_key(stem)
    if re.search(r"Resource\.(java|kt)$", name) and ROUTE_PATTERNS["java"].search(text):
        return "controller", feature_key(stem)
    if lang == "python" and ROUTE_PATTERNS["python"].search(text):
        key = feature_key(stem) or feature_key(parent)
        return "controller", key
    if lang == "python" and name == "views.py":
        return "controller", feature_key(parent)
    if lang == "go" and ROUTE_PATTERNS["go"].search(text):
        return "controller", feature_key(stem) or feature_key(parent)
    if lang in ("js", "ts") and p.suffix in (".ts", ".js", ".mjs") and (
            "routes" in lower_parts or "controllers" in lower_parts or "api" in lower_parts) \
            and ROUTE_PATTERNS["js"].search(text):
        return "controller", feature_key(stem) or feature_key(parent)
    if lang == "dotnet" and re.search(r"\.Map(?:Get|Post|Put|Patch|Delete|Group)\(", text):
        # Minimal APIs (dotnet/eShop: Catalog.API/Apis/CatalogApi.cs). Bootstrap files
        # (Program.cs, *Extensions.cs) only wire groups/health checks: not operations.
        key = feature_key(stem)
        return ("controller", key) if key else None

    # services
    if re.search(r"(Service|ServiceImpl)\.(cs|java|kt|php)$", name) or name.endswith(
            ("_service.py", "_service.rb", ".service.ts", ".service.js", "_service.go", "service.go")):
        return "service", feature_key(stem)
    if any(x in ("services", "service", "usecases", "use_cases", "crud", "domain") for x in lower_parts) \
            and lang in ("python", "ruby", "go", "php", "js", "ts") and p.suffix not in (".tsx", ".jsx", ".vue"):
        return "service", feature_key(stem) or feature_key(parent)

    # frontend
    if p.suffix in (".tsx", ".jsx", ".vue", ".svelte") or name.endswith((".component.ts", ".page.ts")):
        return "frontend", feature_key(stem) or feature_key(parent)
    return None


def find_statuses(repo: Repo, texts: dict[Path, str]) -> tuple[dict[str, str], str]:
    best: tuple[int, dict[str, str], str] = (0, {}, "")
    for p, text in texts.items():
        if "Status" not in text and "status" not in text:
            continue
        lang = LANG[p.suffix.lower()]
        for stack, rx in STATUS_ENUMS:
            if stack != lang and not (stack == "ts" and lang in ("ts", "js")):
                continue
            for m in rx.finditer(text):
                name, body = m.group(1), m.group(2)
                members = parse_enum_members(stack, body)
                if len(members) > best[0]:
                    where = f"{repo.key}:{p.relative_to(repo.root)}"
                    best = (len(members), {code: f"{humanize(snake(label))} ({name})" for code, label in members}, where)
    return best[1], best[2]


def parse_enum_members(stack: str, body: str) -> list[tuple[str, str]]:
    body = re.sub(r"//[^\n]*|/\*.*?\*/|#[^\n]*", "", body, flags=re.S)
    out: list[tuple[str, str]] = []
    if stack == "python":
        for m in re.finditer(r"^\s+([A-Z][A-Z0-9_]*)\s*=\s*(['\"]?)([^'\"\n,]+)\2", body, re.M):
            out.append((m.group(3).strip(), m.group(1)))
    elif stack == "ruby":
        for m in re.finditer(r"(\w+):\s*(\d+|['\"]\w+['\"])", body):
            out.append((m.group(2).strip("'\""), m.group(1)))
    elif stack == "go":
        idx = 0
        for line in body.splitlines():
            m = re.match(r"\s*(\w+)(?:\s+\w+)?(?:\s*=\s*(.+))?$", line)
            if not m or not m.group(1) or m.group(1) == "_":
                if m and m.group(1) == "_":
                    idx += 1
                continue
            val = (m.group(2) or "").strip()
            code = val.strip('"') if val.startswith('"') else str(idx)
            out.append((code, re.sub(r"^\w*?Status", "", m.group(1)) or m.group(1)))
            idx += 1
    else:   # C#, Java, TS: Name [= value], ...
        idx = 0
        for raw in re.split(r",", body):
            item = raw.strip()
            m = re.match(r"([A-Za-z_]\w*)(?:\s*\([^)]*\))?\s*(?:=\s*(.+))?$", item)
            if not m:
                continue
            val = (m.group(2) or "").strip().strip("'\"")
            if val and re.fullmatch(r"-?\d+", val):
                idx = int(val)
                code = val
            elif val:
                code = val
            else:
                code = str(idx)
            out.append((code, m.group(1)))
            idx += 1
    seen, uniq = set(), []
    for code, label in out:
        if code not in seen and label:
            seen.add(code)
            uniq.append((code, label))
    return uniq[:60]


# ── scan rules ───────────────────────────────────────────────────────────────

EXT_GLOBS = {"dotnet": ["*.cs"], "java": ["*.java", "*.kt"], "ts": ["*.ts", "*.tsx"],
             "js": ["*.js", "*.jsx", "*.mjs", "*.vue"], "python": ["*.py"], "go": ["*.go"],
             "ruby": ["*.rb"], "php": ["*.php"]}
CONFIG_GLOBS = ["*.json", "*.yml", "*.yaml", "*.env", "*.properties", "*.config", "*.toml", "*.ini"]
STD_EXCLUDE = ["**/node_modules/**", "**/vendor/**", "**/tests/**", "**/test/**", "**/spec/**",
               "**/__tests__/**", "**/fixtures/**", "**/testdata/**", "**/*.test.*", "**/*.spec.*",
               "**/*_test.go", "**/*_spec.rb"]


def rule(label, pattern, severity, category, scope, fix_hint, exclude=None):
    return {"label": label, "pattern": pattern, "severity": severity, "category": category,
            "scope": scope, "exclude": exclude or STD_EXCLUDE,
            "reference": "derive_domain.py stack pack (draft)", "fixHint": fix_hint}


STACK_PACKS = {
    "python": {
        "py_print_debug": rule("print() left in application code", r"^\s*print\(", "info", "observability",
                               ["*.py"], "Use the logging module (logger.info / logger.debug)."),
        "py_bare_except": rule("Bare except swallows every error", r"except\s*:", "warning", "convention",
                               ["*.py"], "Catch the specific exception (except ValueError:) or re-raise."),
        "py_eval": rule("eval() on dynamic input", r"\beval\(", "error", "security", ["*.py"],
                        "Parse explicitly (json.loads, ast.literal_eval) instead of eval."),
    },
    "js": {
        "js_debugger": rule("debugger statement", r"\bdebugger;", "warning", "convention",
                            ["*.js", "*.jsx", "*.ts", "*.tsx", "*.vue"], "Remove before committing."),
        "js_eval": rule("eval() / new Function()", r"\beval\(|new Function\(", "error", "security",
                        ["*.js", "*.jsx", "*.ts", "*.tsx"], "Avoid dynamic code execution."),
    },
    "java": {
        "java_sysout": rule("System.out / System.err printing", r"System\.(out|err)\.print", "warning",
                            "observability", ["*.java", "*.kt"], "Use the project logger (SLF4J)."),
        "java_print_stack": rule("printStackTrace() instead of logging", r"\.printStackTrace\(\)", "warning",
                                 "observability", ["*.java", "*.kt"], "log.error(\"…\", e) keeps the stack in the logs."),
    },
    "go": {
        "go_fmt_print": rule("fmt.Print* in application code", r"fmt\.Print(ln|f)?\(", "info", "observability",
                             ["*.go"], "Use the structured logger (slog / zap / logrus)."),
        "go_panic": rule("panic() in application code", r"\bpanic\(", "warning", "convention", ["*.go"],
                         "Return an error; reserve panic for programmer errors."),
    },
    "ruby": {
        "rb_debugger": rule("Debugger breakpoint left in code", r"binding\.(pry|irb)|\bbyebug\b|\bdebugger\b",
                            "error", "convention", ["*.rb", "*.erb"], "Remove before committing."),
        "rb_puts": rule("puts in application code", r"^\s*(puts|p)\s", "info", "observability", ["*.rb"],
                        "Use Rails.logger."),
    },
    "php": {
        "php_dump": rule("var_dump / print_r / dd left in code", r"\b(var_dump|print_r|dd|dump)\(", "warning",
                         "convention", ["*.php"], "Remove, or log through the framework logger."),
    },
}


# Applies to every stack. Portable on purpose: the same pattern must behave identically
# in Python `re` (API, ob-admin) and in `grep -E` (zsh engine) — no look-arounds, no
# inline flags, no POSIX [:classes:], no backslash escapes inside [...] (ERE takes
# them literally), and no leading '-' (grep would read an option).
SECRETS_PACK = {
    "conn_string_password": ("Password inside a connection string", r"[Pp](assword|wd)=[^;'" + '"' + r" ]{4,}",
                             "Move it to a secret store / environment variable; rotate it."),
    "aws_access_key": ("AWS access key id", r"AKIA[0-9A-Z]{16}",
                       "Revoke the key in IAM, then load credentials from the environment or a role."),
    "private_key_block": ("Private key committed", r"BEGIN ([A-Z]+ )?PRIVATE KEY",
                          "Remove from the repo and history; rotate the key."),
}


def scan_rules(generic: dict, stacks: set[str]) -> dict:
    rules = json.loads(json.dumps(generic))
    lang_globs = sorted({g for s in stacks for g in EXT_GLOBS.get(s, [])})
    if "hardcoded_secret" in rules:
        rules["hardcoded_secret"]["scope"] = sorted(set(rules["hardcoded_secret"]["scope"]) | set(lang_globs) | set(CONFIG_GLOBS))
    if "todo_comment" in rules:
        rules["todo_comment"]["scope"] = sorted(set(rules["todo_comment"]["scope"]) | set(lang_globs))
    for r in rules.values():
        r["exclude"] = sorted(set(r.get("exclude") or []) | set(STD_EXCLUDE))
    for rid, (label, pattern, hint) in SECRETS_PACK.items():
        rules.setdefault(rid, rule(label, pattern, "critical", "security", lang_globs + CONFIG_GLOBS + ["*.pem", "*.key"], hint))
    for s in sorted(stacks):
        for rid, r in STACK_PACKS.get("js" if s == "ts" else s, {}).items():
            rules.setdefault(rid, r)
    if "dotnet" not in stacks:            # .NET-only rules add nothing elsewhere
        for rid in ("missing_cancellation_token", "direct_db_connection"):
            rules.pop(rid, None)
    return rules


# ── assembly ─────────────────────────────────────────────────────────────────

def derive(domain: dict, repos: list[Repo], max_ops: int) -> tuple[dict, dict]:
    features: dict[str, Feature] = defaultdict(Feature)
    texts: dict[Path, str] = {}
    stacks: set[str] = set()
    status_best: tuple[dict, str] = ({}, "")

    for repo in repos:
        walk(repo)
        for stack, globs in MARKERS.items():
            if any(next(repo.root.glob(g), None) or next(repo.root.glob(f"*/{g}"), None) for g in globs):
                repo.stacks[stack] += 1
        stacks |= {s for s, n in repo.stacks.items() if n >= 3 or s in ("dotnet", "java", "go", "ruby", "php") and n}
        local_texts = {}
        for p in repo.files:
            t = read(p)
            local_texts[p] = t
            c = classify(repo, p, t)
            if not c or not c[1]:
                continue
            role, key = c
            ref = f"{repo.key}:{p.relative_to(repo.root).as_posix()}"
            f = features[key]
            getattr(f, {"controller": "controllers", "service": "services", "frontend": "js"}[role]).append(ref)
            f.repos.add(repo.key)
        st, where = find_statuses(repo, {p: t for p, t in local_texts.items() if not is_test(p.relative_to(repo.root))})
        if len(st) > len(status_best[0]):
            status_best = (st, where)
        texts.update(local_texts)

    # services / frontend whose key extends an entry point's key attach to it:
    # article_publisher (service) → article, product_card (component) → product
    entry_keys = sorted((k for k, f in features.items() if f.controllers), key=len, reverse=True)
    for k, f in list(features.items()):
        if f.controllers or not (f.services or f.js):
            continue
        owner = next((e for e in entry_keys if k.startswith(e + "_")), None)
        if owner:
            features[owner].services += f.services
            features[owner].js += f.js
            features[owner].repos |= f.repos

    # an operation needs an entry point; rank by how much code hangs off it
    ranked = sorted(((k, f) for k, f in features.items() if f.controllers),
                    key=lambda kf: (-(len(kf[1].controllers) * 3 + len(kf[1].services) * 2 + len(kf[1].js)), kf[0]))
    chosen = ranked[:max_ops]
    ops, glossary, xrefs = {}, {}, {}
    for key, f in chosen:
        cap = lambda xs: sorted(dict.fromkeys(xs))[:8]   # noqa: E731
        ops[key] = {"label": f"{humanize(key)} (draft)", "controllers": cap(f.controllers),
                    "services": cap(f.services), "queues": [], "js": cap(f.js)}
        glossary[key] = {"label": humanize(key),
                         "definition": f"Draft: '{humanize(key)}' has {len(f.controllers)} entry point(s) and "
                                       f"{len(f.services)} service(s) in {', '.join(sorted(f.repos))}. "
                                       f"Confirm the meaning with the team.",
                         "see_also": []}
        def first(xs):   # prefer implementations over interfaces (OrderService over IOrderService)
            stems = [Path(x.split(":", 1)[1]).stem for x in xs]
            return next((st for st in stems if not re.match(r"I[A-Z]", st)), stems[0] if stems else None)
        chain = [x for x in (first(f.controllers), first(f.services)) if x]
        xrefs[key] = "Code path: " + " -> ".join(chain)
    keys = list(ops)
    for k in keys:                                   # related terms: shared leading word
        head = k.split("_")[0]
        glossary[k]["see_also"] = [o for o in keys if o != k and o.split("_")[0] == head][:5]

    meta = domain.get("tenant") or {}
    out = {
        "version": "0.1.0",
        "tenant": {"slug": meta.get("slug"), "brand_name": meta.get("brand_name") or meta.get("slug"),
                   "cli_name": meta.get("cli_name") or "ob",
                   "terminology": {"operations": "operations", "statuses": "status codes",
                                   "products": "products", "queues": "queues", "portals": "portals"}},
        "config": domain.get("config") or {"repos": {}},
        "operations": ops,
        "statuses": status_best[0],
        "products": {}, "portals": {},
        "glossary": glossary,
        "glossary_xrefs": xrefs,
        "scan_rules": scan_rules((json.loads((TENANTS / "generic/domain/domain.json").read_text()))["scan_rules"], stacks),
    }
    if domain.get("db_schema"):
        out["db_schema"] = domain["db_schema"]
    if "$schema" in domain:
        out = {"$schema": domain["$schema"], **out}
    report = {
        "repos": {r.key: {"root": str(r.root), "files": len(r.files), "stacks": dict(r.stacks.most_common())} for r in repos},
        "stacks": sorted(stacks),
        "features_seen": len(features), "with_entry_point": len(ranked), "operations": len(ops),
        "dropped": [k for k, _ in ranked[max_ops:]],
        "statuses_from": status_best[1] or None,
        "scan_rules": sorted(out["scan_rules"]),
    }
    return out, report


def write_report(path: Path, slug: str, rep: dict, dom: dict) -> None:
    lines = [f"# Derivation report — `{slug}` (draft, generated by derive_domain.py)", "",
             "Static heuristics only: verify with the team before relying on it.", "",
             "| Repo | Files scanned | Stacks (by file count) |", "|---|---|---|"]
    for k, r in rep["repos"].items():
        lines.append(f"| `{k}` | {r['files']} | {', '.join(f'{s} {n}' for s, n in r['stacks'].items()) or '-'} |")
    lines += ["", f"- Stacks used for scan rules: {', '.join(rep['stacks']) or 'none'}",
              f"- Feature keys seen: {rep['features_seen']} · with an entry point: {rep['with_entry_point']} · "
              f"kept as operations: {rep['operations']}",
              f"- Statuses: {len(dom['statuses'])} from `{rep['statuses_from']}`" if rep["statuses_from"]
              else "- Statuses: no *Status* enum found (left empty)",
              f"- Scan rules: {', '.join(rep['scan_rules'])}"]
    if rep["dropped"]:
        lines.append(f"- Not kept (over --max-ops): {', '.join(rep['dropped'][:30])}")
    lines += ["", "## Operations", "", "| Key | Entry points | Services | Frontend |", "|---|---|---|---|"]
    for k, o in dom["operations"].items():
        lines.append(f"| `{k}` | {len(o['controllers'])} | {len(o['services'])} | {len(o['js'])} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Draft a tenant domain.json from an instance's repos.")
    ap.add_argument("slug")
    ap.add_argument("--repo-dir", action="append", default=[], metavar="KEY=PATH",
                    help="scan PATH for repo KEY (default: $<env> or <workspace>/<slug>/repos/<dir>)")
    ap.add_argument("--max-ops", type=int, default=40)
    ap.add_argument("--dry-run", action="store_true", help="print the summary, write nothing")
    a = ap.parse_args(argv)

    sys.path.insert(0, str(HERE))
    import ob_instance as obi   # noqa: E402  (sibling module; resolves workspace + tenant paths)

    tenant_dir = obi.repo_paths(a.slug)["tenant"]
    dom_path = tenant_dir / "domain" / "domain.json"
    if not dom_path.is_file():
        print(f"✖ {dom_path} not found — create the instance first: obi new {a.slug} --repo <url>", file=sys.stderr)
        return 2
    domain = json.loads(dom_path.read_text(encoding="utf-8"))

    overrides = dict(x.split("=", 1) for x in a.repo_dir)
    repos = []
    for key, spec in (domain.get("config") or {}).get("repos", {}).items():
        root = Path(overrides.get(key) or os.environ.get(spec.get("env", ""), "")
                    or obi.ws(a.slug) / "repos" / spec["default"]).expanduser()
        if not root.is_dir():
            print(f"  ○ {key}: {root} missing — run: obi clone {a.slug}", file=sys.stderr)
            continue
        repos.append(Repo(key, root))
    if not repos:
        print("✖ no repo checkout to derive from", file=sys.stderr)
        return 1

    out, rep = derive(domain, repos, a.max_ops)
    print(f"{a.slug}: stacks {', '.join(rep['stacks']) or '-'} · {rep['operations']} operations "
          f"(of {rep['with_entry_point']} with entry points) · {len(out['statuses'])} statuses · "
          f"{len(out['scan_rules'])} scan rules")
    if not out["operations"]:
        print("▲ no HTTP entry points recognised — the domain still gets stack scan rules", file=sys.stderr)
    if a.dry_run:
        print(json.dumps(rep, indent=2))
        return 0
    dom_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    inst = obi.repo_paths(a.slug)["instance"]
    if inst.is_dir():
        write_report(inst / "DERIVATION.md", a.slug, rep, out)
        print(f"  report  {inst / 'DERIVATION.md'}")
    print(f"  wrote   {dom_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
