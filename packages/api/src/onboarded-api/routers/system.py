"""GET /health and POST /api/v1/admin/reload."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from onboarded_api import __version__, schemas
from onboarded_api.deps import get_settings, get_store
from onboarded_api.services.domain_store import DomainStore
from onboarded_api.settings import Settings

router = APIRouter(tags=["system"])


def health_body(store: DomainStore, settings: Settings, dba_available: bool) -> dict:
    return {
        "status": "ok" if store.slugs and not store.errors else "degraded",
        "version": __version__,
        "tenants": store.slugs,
        "errors": store.errors,
        "features": {"dba": dba_available, "dbaExec": dba_available and settings.dba_exec},
    }


@router.get("/health", response_model=schemas.Health)
def health(request: Request,
           store: Annotated[DomainStore, Depends(get_store)],
           settings: Annotated[Settings, Depends(get_settings)]):
    return health_body(store, settings, getattr(request.app.state, "dba_available", False))


@router.post("/api/v1/admin/reload", response_model=schemas.Reloaded)
def reload(store: Annotated[DomainStore, Depends(get_store)]):
    store.load()
    return {"tenants": store.slugs, "errors": store.errors}
