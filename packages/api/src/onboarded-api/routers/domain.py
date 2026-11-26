"""
Tenant domain — read-only. Canonical routes are tenant-scoped by path:

    GET /api/v1/tenants                              TenantSummary[]
    GET /api/v1/tenants/{slug}                       TenantSummary
    GET /api/v1/tenants/{slug}/domain                full TenantDomain view
    GET /api/v1/tenants/{slug}/operations[?q=]       Operation[]
    GET /api/v1/tenants/{slug}/operations/{id}       Operation
    GET /api/v1/tenants/{slug}/where/{key}           WhereResult   (≈ `ob where`)
    GET /api/v1/tenants/{slug}/statuses[?q=]         Status[]
    GET /api/v1/tenants/{slug}/statuses/{code}       Status
    GET /api/v1/tenants/{slug}/glossary[?q=]         GlossaryTerm[]
    GET /api/v1/tenants/{slug}/glossary/{term}       GlossaryTerm
    GET /api/v1/tenants/{slug}/scan-rules            ScanRule[]
    GET /api/v1/tenants/{slug}/{products|portals|queues}   id-keyed objects
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, Query

from onboarded_api import schemas
from onboarded_api.deps import get_store
from onboarded_api.errors import NotFound
from onboarded_api.services import lookup
from onboarded_api.services.domain_store import DomainStore

router = APIRouter(prefix="/api/v1/tenants", tags=["domain"])
Store = Annotated[DomainStore, Depends(get_store)]


@router.get("", response_model=list[schemas.TenantSummary])
def list_tenants(store: Store):
    return store.summaries()


@router.get("/{slug}", response_model=schemas.TenantSummary)
def get_tenant(slug: str, store: Store):
    return store.summary(slug)


@router.get("/{slug}/domain", response_model=dict[str, Any])
def get_domain(slug: str, store: Store):
    return store.view(slug)


@router.get("/{slug}/operations", response_model=list[schemas.Operation])
def list_operations(slug: str, store: Store, q: Optional[str] = Query(None, max_length=200)):
    return lookup.search_operations(store.view(slug), q)


@router.get("/{slug}/operations/{op_id}", response_model=schemas.Operation)
def get_operation(slug: str, op_id: str, store: Store):
    return {"id": op_id, **store.entry(slug, "operations", op_id, "Operation")}


@router.get("/{slug}/where/{key}", response_model=schemas.WhereResult)
def where(slug: str, key: str, store: Store):
    result = lookup.where(store.view(slug), key)
    if not result["matches"]:
        raise NotFound(f"Nothing matches '{key}' in tenant '{slug}'")
    return result


@router.get("/{slug}/statuses", response_model=list[schemas.Status])
def list_statuses(slug: str, store: Store, q: Optional[str] = Query(None, max_length=200)):
    return lookup.list_statuses(store.view(slug), q)


@router.get("/{slug}/statuses/{code}", response_model=schemas.Status)
def get_status(slug: str, code: str, store: Store):
    desc = store.entry(slug, "statuses", code, "Status")
    trig = (store.view(slug).get("statusTriggers") or {}).get(code)
    return {"code": code, "description": desc, "trigger": trig}


@router.get("/{slug}/glossary", response_model=list[schemas.GlossaryTerm])
def list_glossary(slug: str, store: Store, q: Optional[str] = Query(None, max_length=200)):
    return lookup.search_glossary(store.view(slug), q)


@router.get("/{slug}/glossary/{term}", response_model=schemas.GlossaryTerm)
def get_term(slug: str, term: str, store: Store):
    return {"id": term, **store.entry(slug, "glossary", term, "Glossary term")}


@router.get("/{slug}/scan-rules", response_model=list[schemas.ScanRule])
def list_scan_rules(slug: str, store: Store,
                    severity: Optional[schemas.Severity] = None, category: Optional[str] = None):
    rules = store.collection(slug, "scanRules")
    return [{"id": k, **v} for k, v in rules.items()
            if (not severity or v["severity"] == severity) and (not category or v["category"] == category)]


@router.get("/{slug}/products", response_model=dict[str, Any])
def list_products(slug: str, store: Store):
    return store.collection(slug, "products")


@router.get("/{slug}/portals", response_model=dict[str, Any])
def list_portals(slug: str, store: Store):
    return store.collection(slug, "portals")


@router.get("/{slug}/queues", response_model=dict[str, Any])
def list_queues(slug: str, store: Store):
    return store.collection(slug, "queues")
