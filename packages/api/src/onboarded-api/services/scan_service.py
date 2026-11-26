"""Scan request orchestration (framework-free; the router is a thin wrapper)."""

from __future__ import annotations

from onboarded_api import schemas
from onboarded_api.errors import BadRequest
from onboarded_api.services import scanner
from onboarded_api.services.domain_store import DomainStore
from onboarded_api.settings import Settings


def run_scan(slug: str, body: schemas.ScanRequest, store: DomainStore, settings: Settings) -> dict:
    if not body.paths and body.content is None:
        raise BadRequest("Provide `paths`, `content`, or both.")
    engine = scanner.ScanEngine(store.collection(slug, "scanRules"), body.ruleIds, body.minSeverity)
    files, findings = 0, []
    if body.content is not None:
        files += 1
        findings += engine.scan_text(body.content.text, body.content.filename)
    if body.paths:
        n, f = engine.scan_files(
            scanner.resolve_scan_paths(body.paths, settings.scan_roots, settings.max_scan_files),
            settings.max_scan_bytes)
        files += n
        findings += f
    return scanner.report(slug, files, findings)


