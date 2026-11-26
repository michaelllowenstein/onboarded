"""FastAPI dependencies: everything a router needs comes from app.state via these."""

from __future__ import annotations

from fastapi import Request

from onboarded_api.services.domain_store import DomainStore
from onboarded_api.settings import Settings


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_store(request: Request) -> DomainStore:
    return request.app.state.store
