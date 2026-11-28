#!/usr/bin/env python3
"""Merge twenty-domain-fragment.json into the domain.json that `obi new twenty` created.

Usage (from the onboarded repo root):
    python3 apply-twenty-fragment.py path/to/twenty-domain-fragment.json [slug]

Keeps the tenant/config blocks obi generated (repo key + env var), replaces
operations, statuses and glossary, and clears the generic qe_tests whose
REPO-A/REPO-B paths would not resolve. Writes a .bak next to the file first.
"""
import json
import shutil
import sys
from pathlib import Path

frag_path = Path(sys.argv[1])
slug = sys.argv[2] if len(sys.argv) > 2 else "twenty"
dom_path = Path("packages/core/tenants") / slug / "domain" / "domain.json"
if not dom_path.is_file():
    sys.exit(f"no {dom_path}; run `obi new {slug} --repo ...` first, from the onboarded repo root")

frag = json.loads(frag_path.read_text())
dom = json.loads(dom_path.read_text())

repo_keys = list(dom.get("config", {}).get("repos", {}))
if repo_keys != ["twenty"]:
    sys.exit(f"expected config.repos to be ['twenty'], found {repo_keys}; "
             "pass the repo as .../twenty (or a path ending in /twenty) to obi new")

shutil.copy2(dom_path, dom_path.with_suffix(".json.bak"))
dom["tenant"]["brand_name"] = frag["tenant_brand"]
dom["operations"] = frag["operations"]
dom["statuses"] = frag["statuses"]
dom["glossary"] = frag["glossary"]
dom["qe_tests"] = {}
dom.pop("status_triggers", None)
dom_path.write_text(json.dumps(dom, indent=2, ensure_ascii=False) + "\n")
print(f"updated {dom_path}: {len(dom['operations'])} operations, "
      f"{len(dom['statuses'])} statuses, {len(dom['glossary'])} glossary terms")