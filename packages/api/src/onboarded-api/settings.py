"""
Settings — every knob the API reads, resolved once from the environment.

    OB_REPO_ROOT            monorepo root (default: walk up to the dir holding nx.json)
    OB_API_HOST / _PORT     bind address for `python -m onboarded_api` (127.0.0.1:8000)
    OB_API_CORS_ORIGINS     comma list; default http://localhost:4200
    OB_API_SCAN_ROOTS       os.pathsep list of directories POST /scan may read.
                            Default: $OB_WORKSPACE (instance clones) + the repo's
                            scan fixtures. Paths outside every root are refused.
    OB_API_DBA_EXEC         "1" enables POST .../run (executes SQL). Default off.
    OB_WORKSPACE            instance workspace root (see docs/development/instances.md)
    OB_HOME                 per-user state dir (default ~/.onboarded)

Nothing else in the package reads os.environ — tests build Settings directly.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_TRUE = {"1", "true", "yes", "on"}


def find_repo_root(start: Path | None = None) -> Path:
    env = os.environ.get("OB_REPO_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    here = (start or Path(__file__)).resolve()
    for parent in [here, *here.parents]:
        if (parent / "nx.json").is_file() and (parent / "packages" / "core").is_dir():
            return parent
    raise RuntimeError("Cannot locate the onboarded repo root (set OB_REPO_ROOT).")


@dataclass(frozen=True)
class Settings:
    repo_root: Path
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: tuple[str, ...] = ("http://localhost:4200",)
    scan_roots: tuple[Path, ...] = field(default_factory=tuple)
    dba_exec: bool = False
    home: Path = field(default_factory=lambda: Path.home() / ".onboarded")
    max_scan_files: int = 5000
    max_scan_bytes: int = 2_000_000          # per file

    @property
    def tenants_dir(self) -> Path:
        return self.repo_root / "packages" / "core" / "tenants"

    @property
    def instances_dir(self) -> Path:
        return self.repo_root / "instances"

    @property
    def core_scripts(self) -> Path:
        return self.repo_root / "packages" / "core" / "scripts"

    @classmethod
    def from_env(cls) -> "Settings":
        root = find_repo_root()
        roots: list[Path] = []
        raw = os.environ.get("OB_API_SCAN_ROOTS")
        if raw:
            roots = [Path(p).expanduser().resolve() for p in raw.split(os.pathsep) if p]
        else:
            ws = os.environ.get("OB_WORKSPACE")
            if ws:
                roots.append(Path(ws).expanduser().resolve())
            roots.append((root / "packages" / "cli" / "tests" / "fixtures").resolve())
        origins = tuple(o.strip() for o in os.environ.get(
            "OB_API_CORS_ORIGINS", "http://localhost:4200").split(",") if o.strip())
        return cls(
            repo_root=root,
            host=os.environ.get("OB_API_HOST", "127.0.0.1"),
            port=int(os.environ.get("OB_API_PORT", "8000")),
            cors_origins=origins,
            scan_roots=tuple(roots),
            dba_exec=os.environ.get("OB_API_DBA_EXEC", "").lower() in _TRUE,
            home=Path(os.environ.get("OB_HOME", Path.home() / ".onboarded")).expanduser(),
        )
