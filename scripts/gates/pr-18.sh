# shellcheck shell=bash
# shellcheck disable=SC2034,SC2154
# SC2034: PR_* entries are read by scripts/pr.sh, not here.
# SC2154: PY, REPO, API_URL, GATE_* are set by scripts/gates/lib.sh before this file is sourced.
# PR-18 — complete Nx project.json for every package; scripts/py; nx.json defaults
PR_TITLE[18]="Nx projects — complete project.json for all 8 packages, scripts/py, nx.json"
PR_BRANCH[18]="chore/nx-projects"
PR_BASE[18]="fix/lint-findings"

_projects_valid() {  # structure + cross-references, no Nx needed
  "$PY" - <<'PYEOF'
import json, os, pathlib, re, sys
R = pathlib.Path(".")
bad = []
dirs = sorted(p.name for p in (R / "packages").iterdir() if p.is_dir())
projects = {}
for d in dirs:
    f = R / "packages" / d / "project.json"
    if not f.is_file():
        bad.append(f"{d}: no project.json"); continue
    p = json.loads(f.read_text())
    projects[p.get("name")] = p
    for k, want in (("name", f"@onboarded/{d}"), ("root", f"packages/{d}")):
        if p.get(k) != want: bad.append(f"{d}: {k} = {p.get(k)!r}, want {want!r}")
    for k in ("$schema", "projectType", "tags", "targets"):
        if k not in p: bad.append(f"{d}: missing {k}")
    if p.get("projectType") not in ("application", "library"): bad.append(f"{d}: bad projectType")
names = set(projects)
for n, p in projects.items():
    for dep in p.get("implicitDependencies", []):
        if dep not in names: bad.append(f"{n}: implicitDependency {dep} is not a project")
    for t, spec in p["targets"].items():
        for dep in spec.get("dependsOn", []):
            if isinstance(dep, dict):
                for pr in dep.get("projects", []):
                    if pr not in names: bad.append(f"{n}:{t} dependsOn unknown project {pr}")
                    elif dep["target"] not in projects[pr]["targets"]:
                        bad.append(f"{n}:{t} dependsOn {pr}:{dep['target']} which does not exist")
            elif not dep.startswith("^") and dep not in p["targets"]:
                bad.append(f"{n}:{t} dependsOn missing target {dep}")
        o = spec.get("options", {})
        for c in o.get("commands") or ([o["command"]] if "command" in o else []):
            for s in re.findall(r"(?<![\w/.])(?:\.\./\.\./)?scripts/[\w./-]+", c):  # not inside a longer path
                path = (R / p["root"] / s) if s.startswith("../../") else (R / s)
                if not path.exists(): bad.append(f"{n}:{t} references missing {s}")
                elif not os.access(path, os.X_OK) and path.suffix != ".py": bad.append(f"{n}:{t} {s} not executable")
# package.json scripts must point at targets that exist
scripts = json.loads((R / "package.json").read_text()).get("scripts", {})
for name, cmd in scripts.items():
    for verb, proj in re.findall(r"\bnx (serve|build|test|lint|typecheck) (@onboarded/[\w-]+)", cmd):
        if proj not in names: bad.append(f"package.json {name}: unknown project {proj}")
        elif verb not in projects[proj]["targets"]: bad.append(f"package.json {name}: {proj} has no '{verb}' target")
    for proj, tgt in re.findall(r"\bnx run (@onboarded/[\w-]+):([\w-]+)", cmd):
        if proj not in names or tgt not in projects[proj]["targets"]: bad.append(f"package.json {name}: no {proj}:{tgt}")
print("\n".join(bad) or f"{len(projects)} projects, {sum(len(p['targets']) for p in projects.values())} targets: ok")
sys.exit(1 if bad else 0)
PYEOF
}

_default_base_exists() {
  local base
  base=$("$PY" -c 'import json;print(json.load(open("nx.json"))["defaultBase"])')
  git rev-parse --verify -q "$base" >/dev/null || git rev-parse --verify -q "origin/$base" >/dev/null ||
    { echo "nx.json defaultBase '$base' is not a branch here (nx affected would fail)"; return 1; }
  echo "defaultBase $base ok"
}

_targets_run() {  # the cheap targets, exactly as Nx would run them
  ( cd packages/admin-cli && ../../scripts/py -m onboarded_admin --help >/dev/null ) &&
  scripts/py -m onboarded_api --help >/dev/null &&
  scripts/py -m dba --help >/dev/null &&
  scripts/py -m onboarded_feedback --version &&
  scripts/py packages/core/scripts/validate_domain.py --all >/dev/null &&
  scripts/py packages/core/scripts/generate_adapters.py --all --ts-only >/dev/null &&
  git diff --exit-code --stat -- packages/shared/src/lib/tenants
}

gate_18() {
  step "scripts/py runs the workspace interpreter" -- scripts/py -c 'import onboarded_api, dba, onboarded_admin, onboarded_feedback'
  step "every package has a valid project.json"    -- _projects_valid
  step "nx.json defaultBase is a real branch"      -- _default_base_exists
  step "cheap targets run as Nx would"             -- _targets_run
  if [ -x node_modules/.bin/nx ]; then
    step "nx loads every package as a project" --slow -- bash -c '[ "$(npx nx show projects | grep -c "^@onboarded/")" -eq "$(find packages -mindepth 2 -maxdepth 2 -name project.json | wc -l)" ]'
    step "nx lint (python + shell)" --slow -- npx nx run-many -t lint --exclude=@onboarded/portal
  else
    _skip "nx loads every package as a project" "npm install (node_modules/.bin/nx missing)"
    _skip "nx lint (python + shell)" "npm install (node_modules/.bin/nx missing)"
  fi
}

smoke_18() {
  cat <<'EOF2'
- npx nx show projects  → 8 @onboarded/* projects; npx nx graph shows core → shared → portal and api/admin-cli edges
- npx nx run-many -t lint · npx nx run-many -t test --exclude=@onboarded/feedback  (feedback: roadmap O6)
- npx nx serve @onboarded/api  and  npx nx serve @onboarded/portal  (both continuous; portal regenerates snapshots first)
- npx nx run @onboarded/admin-cli:cli -- tenants
- npx nx affected -t test   (uses defaultBase master)
EOF2
}
