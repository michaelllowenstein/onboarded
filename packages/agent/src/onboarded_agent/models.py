"""
models.py — every shape that crosses a tool boundary, as Pydantic v2 models.

The same models are used three ways, so they can never drift:
  * MCP tool results (structured content, read by Claude Code / Cursor / any MCP client)
  * the agent loop's tool results (serialised to JSON for the model)
  * the agent's final answer (`AgentAnswer`), whose JSON Schema *is* the
    `submit_answer` tool schema — the model cannot finish without matching it.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

REF_RE = re.compile(r"^[A-Za-z0-9_.-]+:[^\x00]+$")       # repo:relative/path


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FileRef(_Model):
    """One file an operation is implemented in, resolved against the instance clones."""
    ref: str = Field(description="repo:path, exactly as in domain.json")
    role: Literal["controller", "service", "js"]
    exists: bool = Field(description="false when the clone is missing or the path moved")


class Operation(_Model):
    key: str
    label: str
    files: list[FileRef]
    queues: list[str] = Field(default=[], description="queue / topic names (not files)")


class OperationSummary(_Model):
    key: str
    label: str
    file_count: int


class SearchHit(_Model):
    kind: Literal["operation", "glossary", "status"]
    key: str
    label: str
    score: float = Field(description="BM25 relevance; higher is better, comparable within one query")


class StatusEntry(_Model):
    code: str
    label: str


class GlossaryEntry(_Model):
    key: str
    label: str
    definition: str
    see_also: list[str] = []


class FileSlice(_Model):
    """A window of one file. `text` is untrusted repository content with secrets redacted."""
    ref: str
    start: int
    end: int
    total_lines: int
    text: str
    redactions: int = Field(description="secrets masked in this slice")
    truncated: bool


class GrepHit(_Model):
    ref: str
    line: int
    text: str


class GrepResult(_Model):
    pattern: str
    hits: list[GrepHit]
    truncated: bool


class ScanFinding(_Model):
    rule: str
    severity: str
    ref: str
    line: int
    match: str


class AgentAnswer(_Model):
    """The only way an agent run can end. Validated before it is accepted."""
    answer: str = Field(min_length=20, max_length=1500,
                        description="2-6 sentences for an engineer new to the codebase")
    operation: str | None = Field(
        default=None, description="the domain operation key this question is about, if any")
    files: list[str] = Field(min_length=1, max_length=8,
                             description="repo:path of every file the answer relies on")
    confidence: Literal["low", "medium", "high"]

    @field_validator("files")
    @classmethod
    def _refs(cls, v: list[str]) -> list[str]:
        bad = [f for f in v if not REF_RE.match(f)]
        if bad:
            raise ValueError(f"files must be repo:path refs, got {bad}")
        return v