"""
DomainStore — loads every tenant's domain.json once and serves the camelCase
view (packages/core/scripts/domain_view.py) from memory.

Load errors are kept per tenant instead of failing the whole process, so one
broken domain.json shows up as `/health → degraded` with the reason, and the
other tenants keep working.
"""

from __future__ import annotations

import importlib.util
import json
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

from onboarded_api.errors import NotFound


def load_domain_view_module(core_scripts: Path) -> ModuleType:
    """Import packages/core/scripts/domain_view.py by path (it is not a package)."""
    path = core_scripts / "domain_view.py"
    spec = importlib.util.spec_from_file_location("ob_domain_view", path)
    if not spec or not spec.loader:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DomainStore:
    def __init__(self, tenants_dir: Path, core_scripts: Path):
        self.tenants_dir = tenants_dir
        self._dv = load_domain_view_module(core_scripts)
        self._lock = threading.Lock()
        self._raw: dict[str, dict[str, Any]] = {}
        self._views: dict[str, dict[str, Any]] = {}
        self.errors: dict[str, str] = {}

    # ── loading ────────────────────────────────────────────────────────────
    def load(self) -> "DomainStore":
        raw: dict[str, dict] = {}
        views: dict[str, dict] = {}
        errors: dict[str, str] = {}
        if self.tenants_dir.is_dir():
            for d in sorted(p for p in self.tenants_dir.iterdir() if p.is_dir()):
                f = d / "domain" / "domain.json"
                if not f.is_file():
                    continue
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    slug = (data.get("tenant") or {}).get("slug") or d.name
                    raw[slug] = data
                    views[slug] = self._dv.to_view(data)
                except Exception as e:  # noqa: BLE001 — report, don't crash
                    errors[d.name] = f"{type(e).__name__}: {e}"
        with self._lock:
            self._raw, self._views, self.errors = raw, views, errors
        return self

    # ── reads ──────────────────────────────────────────────────────────────
    @property
    def slugs(self) -> list[str]:
        return sorted(self._views)

    def view(self, slug: str) -> dict[str, Any]:
        v = self._views.get(slug.lower())
        if v is None:
            known = ", ".join(self.slugs) or "none"
            raise NotFound(f"Tenant '{slug}' not found (loaded: {known})")
        return v

    def raw(self, slug: str) -> dict[str, Any]:
        self.view(slug)                       # same NotFound message
        return self._raw[slug.lower()]

    def summary(self, slug: str) -> dict[str, Any]:
        return self._dv.summary(self.raw(slug))

    def summaries(self) -> list[dict[str, Any]]:
        return [self.summary(s) for s in self.slugs]

    def collection(self, slug: str, name: str) -> dict[str, Any]:
        return self.view(slug).get(name) or {}

    def entry(self, slug: str, collection: str, key: str, noun: str) -> Any:
        items = self.collection(slug, collection)
        if key not in items:
            raise NotFound(f"{noun} '{key}' not found in tenant '{slug}'")
        return items[key]
