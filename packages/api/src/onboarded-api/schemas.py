"""
Response/request models. Field names are the wire names (camelCase) so the
OpenAPI document matches packages/shared tenant.types.ts one-to-one, and
`openapi-typescript` output can replace the hand-written API types later.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Severity = Literal["critical", "error", "warning", "info"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="allow")   # tolerate tenant-specific extra fields


class Problem(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str


class Features(BaseModel):
    dba: bool
    dbaExec: bool


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    tenants: list[str]
    errors: dict[str, str]
    features: Features


class TenantSummary(BaseModel):
    slug: str
    brandName: str
    cliName: str
    version: str
    terminology: dict[str, str]
    counts: dict[str, int]
    dialect: Optional[str] = None
    database: Optional[str] = None


class Operation(_Model):
    id: str
    label: str
    controllers: list[str] = []
    services: list[str] = []
    queues: list[str] = []
    js: list[str] = []
    tables: Optional[list[str]] = None
    clusters: Optional[list[str]] = None


class Status(BaseModel):
    code: str
    description: str
    trigger: Optional[str] = None


class GlossaryTerm(_Model):
    id: str
    label: str
    definition: str
    seeAlso: list[str] = []


class ScanRule(_Model):
    id: str
    label: str
    pattern: str
    severity: Severity
    category: str
    scope: list[str] = []
    repos: list[str] = []
    exclude: list[str] = []
    reference: str = ""
    fixHint: str = ""


class WhereMatch(BaseModel):
    kind: Literal["operation", "product", "glossary", "status"]
    id: str
    label: str
    exact: bool


class WhereResult(BaseModel):
    key: str
    matches: list[WhereMatch]
    operation: Optional[dict[str, Any]] = None


class ScanContent(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    text: str = Field(..., max_length=1_000_000)


class ScanRequest(BaseModel):
    paths: list[str] = []
    content: Optional[ScanContent] = None
    ruleIds: Optional[list[str]] = None
    minSeverity: Severity = "info"


class ScanFinding(BaseModel):
    ruleId: str
    ruleLabel: str
    severity: Severity
    category: str
    file: str
    line: int
    match: str
    fixHint: str


class ScanReport(BaseModel):
    tenant: str
    filesScanned: int
    findings: list[ScanFinding]
    summary: dict[str, int]
    exitCode: Literal[0, 1, 2, 3]


class Reloaded(BaseModel):
    tenants: list[str]
    errors: dict[str, str]


# ── DBA (PR-10) ──────────────────────────────────────────────────────────────

class TicketScript(BaseModel):
    name: str
    label: str
    destructive: bool


class TicketSummary(BaseModel):
    id: str
    label: str
    scripts: list[TicketScript]
    hasRunbook: bool


class TicketDetail(TicketSummary):
    runbook: Optional[str] = None


class ScriptSource(BaseModel):
    ticket: str
    name: str
    destructive: bool
    sql: str


class RunRequest(BaseModel):
    sandbox: bool = True
    maxRows: int = Field(200, ge=1, le=5000)
    continueOnError: bool = False


class ResultSetView(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    rowsAffected: int
    error: Optional[str]
    batchIndex: int
    resultIndex: int
    messages: list[str]


class RunResult(BaseModel):
    label: str
    mode: Literal["live", "sandbox"]
    target: str
    ok: bool
    results: list[ResultSetView]


class InstanceRepo(BaseModel):
    key: str
    url: str
    ref: str = "main"
    commit: Optional[str] = None


class InstanceDb(BaseModel):
    dialect: Optional[str] = None
    name: Optional[str] = None


class InstanceSummary(BaseModel):
    slug: str
    name: str
    status: str
    classification: str
    industry: Optional[str] = None
    repos: list[InstanceRepo]
    db: InstanceDb
    active: bool
