#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# scripts/demo.sh — ad-hoc demos of Onboarded on any repository
#                   (runbook: docs/development/runbook-demos.md)
#
#   scripts/demo.sh new  <git-url|path>[@ref] [--slug S] [--name "Name"] [--max-ops N]
#                         instance → clone → draft domain → validate + generate →
#                         active instance, API reload, portal demo snapshot
#   scripts/demo.sh tour [SLUG] [--pause]   scripted walk-through (Enter between steps with --pause)
#   scripts/demo.sh use  SLUG               switch the active demo (CLI, API, portal snapshot)
#   scripts/demo.sh portal [SLUG]           point the portal's `demo` build at SLUG
#   scripts/demo.sh list                    demo instances (▶ = active)
#   scripts/demo.sh rm   SLUG [--force]     delete a demo instance completely
#
# Demo instances are created --confidential: tenant, manifest, generated adapters and
# snapshots live in $OB_WORKSPACE and are git-excluded, so nothing reaches a commit.
# They are tagged industry=demo; `rm` refuses anything else unless --force.
#
# Env: OB_WORKSPACE (instance workspace), OB_API_URL (default http://127.0.0.1:8000)
# Exit: 0 ok · 1 a step failed · 2 usage
# ─────────────────────────────────────────────────────────────────────────────
set -uo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$REPO" || exit 2

PYW="$REPO/scripts/py"
OBI=("$PYW" "$REPO/packages/core/scripts/ob_instance.py")
API_URL=${OB_API_URL:-http://127.0.0.1:8000}
DEMO_TS="$REPO/packages/shared/src/lib/tenants/demo.ts"

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then B=$'\033[1m' D=$'\033[2m' G=$'\033[32m' R=$'\033[31m' Y=$'\033[33m' N=$'\033[0m'
else B="" D="" G="" R="" Y="" N=""; fi
say()  { printf '%s\n' "$*"; }
ok()   { printf '  %s✔%s %s\n' "$G" "$N" "$*"; }
warn() { printf '  %s▲%s %s\n' "$Y" "$N" "$*" >&2; }
die()  { printf '%s✖ %s%s\n' "$R" "$*" "$N" >&2; exit "${2:-1}"; }
usage() { sed -n '3,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; }

active() { cat "$HOME/.onboarded/active" 2>/dev/null || true; }

# slug from a URL or path: last path segment, .git and @ref stripped, [a-z0-9_], starts with a letter
slug_for() {
  local s=${1%/}
  s=${s##*/}; s=${s%%@*}; s=${s%.git}
  s=$(printf '%s' "$s" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9' '_' | sed -E 's/_+/_/g; s/^_+//; s/_+$//')
  case $s in [a-z]*) ;; *) s="d_$s" ;; esac
  printf '%s' "${s:0:31}"
}

manifest_field() {  # manifest_field SLUG FIELD
  "$PYW" - "$1" "$2" <<'PY'
import json, sys
sys.path.insert(0, "packages/core/scripts")
import ob_instance as obi
p = obi.manifest_path(sys.argv[1])
print(json.loads(p.read_text()).get(sys.argv[2], "") if p.is_file() else "")
PY
}

is_demo() { [ "$(manifest_field "$1" industry)" = demo ]; }

api_reload() {
  if curl -sf -X POST "$API_URL/api/v1/admin/reload" -o /dev/null 2>/dev/null; then
    ok "API at $API_URL reloaded — tenant '$1' is live at $API_URL/api/v1/tenants/$1"
  else
    say "  ${D}○ API not running at $API_URL (start it with: just api) — the CLI works without it${N}"
  fi
}

portal_snapshot() {  # point the portal `demo` configuration at SLUG
  local slug=$1
  [ -f "$REPO/packages/shared/src/lib/tenants/$slug.ts" ] ||
    die "no TS snapshot for '$slug' — run: scripts/demo.sh use $slug"
  printf "// Written by scripts/demo.sh — the tenant the portal's \`demo\` configuration shows.\n// Gitignored; switch with: scripts/demo.sh use <slug>\nexport { TENANT_DOMAIN } from './%s';\n" "$slug" > "$DEMO_TS"
  ok "portal demo → $slug   (npx nx serve @onboarded/portal -c demo)"
}

cmd_new() {
  local src="" slug="" name="" max_ops=40
  while [ $# -gt 0 ]; do
    case $1 in
      --slug) slug=$2; shift ;;
      --name) name=$2; shift ;;
      --max-ops) max_ops=$2; shift ;;
      -*) die "new: unknown option $1" 2 ;;
      *) [ -z "$src" ] && src=$1 || die "new: one repository at a time" 2 ;;
    esac
    shift
  done
  [ -n "$src" ] || usage
  # local directory → absolute path (git clone accepts it like a URL)
  local base=${src%@*} ref=""
  [ "$base" != "$src" ] && ref="@${src##*@}"
  if [ -d "$base" ]; then src="$(cd "$base" && pwd)$ref"; fi
  slug=${slug:-$(slug_for "$src")}
  name=${name:-$slug}

  say "${B}Demo instance '$slug'${N}  ←  $src"
  local t0=$SECONDS
  "${OBI[@]}" new "$slug" --repo "$src" --name "$name" --industry demo --confidential >/dev/null ||
    die "obi new failed (exists already? scripts/demo.sh rm $slug)"
  ok "instance created (confidential: kept out of git)"
  "${OBI[@]}" clone "$slug" || die "clone failed"
  "$PYW" packages/core/scripts/derive_domain.py "$slug" --max-ops "$max_ops" | sed 's/^/  /' ||
    die "derive failed"
  "${OBI[@]}" generate "$slug" >/dev/null || die "validate/generate failed — see: ${OBI[*]} generate $slug"
  ok "domain validated, adapters + TS snapshot generated"
  "${OBI[@]}" use "$slug" >/dev/null && ok "active instance → $slug (ob-admin and ob default to it)"
  api_reload "$slug"
  portal_snapshot "$slug"
  say ""
  say "${B}Ready in $((SECONDS - t0))s.${N} Next: ${B}scripts/demo.sh tour $slug --pause${N}"
  say "  report: instances/$slug/DERIVATION.md"
}

cmd_use() {
  local slug=${1:-}; [ -n "$slug" ] || usage
  is_demo "$slug" || warn "'$slug' is not a demo instance (fine — switching anyway)"
  "${OBI[@]}" use "$slug" >/dev/null || die "no instance '$slug'"
  ok "active instance → $slug"
  api_reload "$slug"
  portal_snapshot "$slug"
}

cmd_portal() { portal_snapshot "${1:-$(active)}"; }

cmd_list() {
  "$PYW" - "$(active)" <<'PY'
import json, sys
sys.path.insert(0, "packages/core/scripts")
import ob_instance as obi
active = sys.argv[1]
rows = []
for s in obi.all_slugs():
    m = json.loads(obi.manifest_path(s).read_text())
    if m.get("industry") != "demo":
        continue
    repo = (m.get("repos") or [{}])[0]
    dom = obi.repo_paths(s)["tenant"] / "domain" / "domain.json"
    ops = len(json.loads(dom.read_text()).get("operations", {})) if dom.is_file() else 0
    rows.append(("▶" if s == active else " ", s, m["status"], str(ops), repo.get("url", "")))
if not rows:
    print("no demo instances — scripts/demo.sh new <git-url|path>")
for r in rows:
    print(f"{r[0]} {r[1]:<24} {r[2]:<10} {r[3]:>4} ops  {r[4]}")
PY
}

cmd_rm() {
  local slug="" force=0
  while [ $# -gt 0 ]; do case $1 in --force) force=1 ;; *) slug=$1 ;; esac; shift; done
  [ -n "$slug" ] || usage
  [ "$force" = 1 ] || is_demo "$slug" || die "'$slug' is not a demo instance (industry≠demo). Use --force if you are sure."
  if "${OBI[@]}" db-drop "$slug" --yes >/dev/null 2>&1; then ok "database ob_$slug dropped"; fi
  "$PYW" - "$slug" <<'PY' || die "removal failed"
import shutil, sys
sys.path.insert(0, "packages/core/scripts")
import ob_instance as obi
slug = sys.argv[1]
for p in [*obi.repo_paths(slug).values(), *obi.generated_paths(slug)]:
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.is_dir():
        shutil.rmtree(p)
shutil.rmtree(obi.ws(slug), ignore_errors=True)
(obi.ENV_DIR / f"{slug}.env").unlink(missing_ok=True)
if obi.ACTIVE_FILE.exists() and obi.ACTIVE_FILE.read_text().strip() == slug:
    obi.ACTIVE_FILE.unlink()
obi.sync_git_exclude()
PY
  if grep -q "'./$slug'" "$DEMO_TS" 2>/dev/null; then rm -f "$DEMO_TS"; fi
  ok "removed '$slug' (instance, tenant, adapters, snapshot, workspace, env)"
  api_reload "$slug" >/dev/null
}

# ── tour ─────────────────────────────────────────────────────────────────────
PAUSE=0
step() {  # step "title" cmd...
  local title=$1; shift
  printf '\n%s── %s%s\n%s$ %s%s\n' "$B" "$title" "$N" "$D" "$*" "$N"
  "$@"
  local rc=$?
  [ "$rc" -ne 0 ] && printf '%s(exit %s)%s\n' "$D" "$rc" "$N"
  if [ "$PAUSE" = 1 ]; then read -r -p "${D}[Enter]${N} " _ </dev/tty || true; fi
  return 0
}

cmd_tour() {
  local slug=""
  while [ $# -gt 0 ]; do case $1 in --pause) PAUSE=1 ;; *) slug=$1 ;; esac; shift; done
  slug=${slug:-$(active)}
  [ -n "$slug" ] || die "no active instance — scripts/demo.sh new <repo>" 2
  # One backend for the whole tour, chosen up front: the API when it answers, else local.
  # Scans are always local — the API only reads paths under its OB_API_SCAN_ROOTS.
  local adm backend
  if curl -sf -o /dev/null "$API_URL/health" 2>/dev/null; then
    adm=("$PYW" -m onboarded_admin --api "$API_URL" -t "$slug"); backend="API $API_URL"
  else
    adm=("$PYW" -m onboarded_admin --local -t "$slug"); backend="local (no API running)"
  fi
  local scan_cmd=("$PYW" -m onboarded_admin --local -t "$slug")
  local info
  info=$("$PYW" - "$slug" <<'PY'
import json, sys
sys.path.insert(0, "packages/core/scripts")
import ob_instance as obi
s = sys.argv[1]
d = json.loads((obi.repo_paths(s)["tenant"] / "domain" / "domain.json").read_text())
ops = list(d.get("operations", {}))
repo = (json.loads(obi.manifest_path(s).read_text()).get("repos") or [{}])[0]
print(ops[0] if ops else "")
print(ops[1] if len(ops) > 1 else "")
print(next(iter(d.get("statuses", {})), ""))
print(obi.ws(s) / "repos" / repo.get("dir", ""))
PY
) || die "no instance '$slug'"
  local op1 op2 code repo_dir
  { read -r op1; read -r op2; read -r code; read -r repo_dir; } <<<"$info"

  say "${B}Onboarded tour — $slug${N}  ${D}(repo: $repo_dir · backend: $backend)${N}"
  step "1. What did Onboarded learn about this codebase?" "${adm[@]}" tenant
  step "2. The business operations it found"               "${adm[@]}" ops
  if [ -n "$op1" ]; then
    step "3. Where does '$op1' live? (entry point → services → UI)" "${adm[@]}" where "$op1"
    step "4. Fuzzy lookup — you don't need the exact name"   "${adm[@]}" where "${op1:0:4}"
  fi
  [ -n "$op2" ] && step "5. Glossary entry"                  "${adm[@]}" explain "$op2"
  [ -n "$code" ] && step "6. Status codes, from the code's own enum" "${adm[@]}" status
  step "7. Rules tuned to this stack"                         "${adm[@]}" rules
  step "8. Scan the whole repository (exit code = worst severity)" \
       bash -c 'cd "$1" && shift && "$@" scan . -s warning | tail -n 25; exit "${PIPESTATUS[0]}"' _ "$repo_dir" "${scan_cmd[@]}"
  step "9. The same data over REST"                           bash -c \
       'curl -sf "$0/api/v1/tenants/$1" || echo "(API not running — just api)"' "$API_URL" "$slug"
  say ""
  say "${B}Portal:${N} npx nx serve @onboarded/portal -c demo   →  http://localhost:4200"
  say "${D}Report of what was inferred: instances/$slug/DERIVATION.md${N}"
}

[ $# -ge 1 ] || usage
cmd=$1; shift
case $cmd in
  new|tour|use|portal|list|rm) "cmd_$cmd" "$@" ;;
  -h|--help|help) usage ;;
  *) usage ;;
esac
