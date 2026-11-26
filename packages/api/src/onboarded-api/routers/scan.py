"""
POST /api/v1/tenants/{slug}/scan  — ScanRequest → ScanReport

Body carries either `content` (inline snippet, never touches disk — used by the
portal's Live Scan) or `paths` (must sit under OB_API_SCAN_ROOTS), or both.
The report's `exitCode` follows the CLI contract (0 clean · 1 critical · 2 error · 3 warning).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from onboarded_api import schemas
from onboarded_api.deps import get_settings, get_store
from onboarded_api.services.scan_service import run_scan
from onboarded_api.services.domain_store import DomainStore
from onboarded_api.settings import Settings

router = APIRouter(prefix="/api/v1/tenants", tags=["scan"])


@router.post("/{slug}/scan", response_model=schemas.ScanReport)
def scan(slug: str, body: schemas.ScanRequest,
         store: Annotated[DomainStore, Depends(get_store)],
         settings: Annotated[Settings, Depends(get_settings)]):
    return run_scan(slug, body, store, settings)
