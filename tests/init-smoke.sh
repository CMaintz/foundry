#!/usr/bin/env bash
# Smoke test for scripts/foundry-init.sh: scaffold a throwaway repo per stack from THIS
# checkout (FOUNDRY_RAW=file://), then check the expected files exist and parse, the
# generated workflows pass actionlint, and a second run changes nothing.
#   Usage: tests/init-smoke.sh [stack...]    (default: every stack)
#   Env:   ACTIONLINT  path to actionlint (default: on PATH; skipped if absent)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ACTIONLINT="${ACTIONLINT:-actionlint}"
STACKS=("$@")
[ ${#STACKS[@]} -gt 0 ] || STACKS=(ts java php kotlin dotnet python)
# Point the scaffolder at THIS checkout. Exported once at top level so every per-test
# subshell inherits it (a per-subshell export would trip shellcheck SC2030/SC2031).
export FOUNDRY_RAW="file://$ROOT" FOUNDRY_REF="v0.0.0-smoke"

fail() { echo "FAIL [$stack]: $*" >&2; exit 1; }

# The foundry-task layout: one-line verbs that run the cached, digest-checked bodies for
# the stack, so a pin bump alone updates them.
check_layout() { # <mise.toml> <stack>
  grep -qxF "FOUNDRY_STACK = \"$2\"" "$1" || fail "$1 does not set FOUNDRY_STACK = $2"
  grep -qE '^foundry-task [0-9a-f]{64}$' "$1" || fail "$1 does not fetch foundry-task"
  for verb in fix lint typecheck test audit; do
    grep -qF "/foundry-task\" $verb'" "$1" || fail "$1: $verb does not run foundry-task"
  done
}

snapshot() { find . -path ./.git -prune -o -type f ! -name '*.log' -print0 | sort -z | xargs -0 sha256sum; }

for stack in "${STACKS[@]}"; do
  dir="$(mktemp -d)"
  (
    cd "$dir"
    git init -q
    # A TS repo onboarding already has a package.json; seed one so init can inject the
    # gate devDeps (prettier, knip/ts-morph/jscpd) into it.
    if [ "$stack" = ts ]; then printf '{"name":"smoke","version":"0.0.0","private":true}\n' > package.json; fi
    bash "$ROOT/scripts/foundry-init.sh" "$stack" > first.log 2>&1 || { cat first.log; fail "init exited non-zero"; }

    expected=(mise.toml .habit-hooks/config.toml .gitleaks.toml renovate.json
      .github/workflows/gate.yml .github/workflows/security.yml .github/workflows/ratchet.yml
      .github/workflows/foundry-bump.yml)
    case "$stack" in
      ts) expected+=(tsconfig.json .jscpd.json .prettierrc.json .github/workflows/bootstrap.yml) ;;
      java) expected+=(pmd/ruleset.xml config/pmd/no-var.xml .jscpd.json .github/workflows/bootstrap.yml) ;;
      dotnet) expected+=(Directory.Build.props .editorconfig .github/workflows/bootstrap.yml) ;;
      php) expected+=(.github/workflows/bootstrap.yml) ;;
      python) expected+=(ruff.toml .github/workflows/bootstrap.yml) ;;
    esac
    for f in "${expected[@]}"; do [ -s "$f" ] || fail "missing or empty: $f"; done
    if [ "$stack" = ts ]; then
      for d in knip ts-morph jscpd prettier; do
        grep -q "\"$d\"" package.json || fail "package.json missing TS gate devDep: $d"
      done
    fi
    grep -qxF '.foundry/' .gitignore || fail ".gitignore lacks .foundry/"
    grep -qxF '.claude/worktrees/' .gitignore || fail ".gitignore lacks .claude/worktrees/"
    if [ "$stack" = python ]; then
      grep -qxF '.venv/' .gitignore || fail ".gitignore lacks .venv/"
      python3 -c 'import tomllib; tomllib.load(open("ruff.toml", "rb"))' || fail "ruff.toml does not parse"
    fi
    grep -q '@v0.0.0-smoke' .github/workflows/security.yml || fail "workflows not pinned to FOUNDRY_REF"
    grep -q 'workflows/foundry-bump.yml@v0.0.0-smoke' .github/workflows/foundry-bump.yml \
      || fail "foundry-bump.yml does not call the pinned bump workflow"

    # Facade stacks get a gate.yml that pins the gate.yml facade + passes `stack`; only
    # kotlin (no reusable workflow yet) gets the inline `mise run gate`.
    case "$stack" in
      kotlin) grep -q 'mise run gate' .github/workflows/gate.yml || fail "kotlin gate.yml is not the inline gate" ;;
      *) grep -q 'workflows/gate.yml@v0.0.0-smoke' .github/workflows/gate.yml || fail "$stack gate.yml does not pin the facade"
         grep -q "stack: \"$stack\"" .github/workflows/gate.yml || fail "$stack gate.yml does not pass stack: $stack" ;;
    esac

    check_layout mise.toml "$stack"

    python3 - <<'PY' || fail "a generated config does not parse"
import json, tomllib
for f in ("mise.toml", ".habit-hooks/config.toml", ".gitleaks.toml"):
    tomllib.load(open(f, "rb"))
json.load(open("renovate.json"))
PY

    if command -v "$ACTIONLINT" > /dev/null 2>&1; then
      "$ACTIONLINT" -shellcheck= .github/workflows/*.yml || fail "generated workflows fail actionlint"
    fi

    before="$(snapshot)"
    bash "$ROOT/scripts/foundry-init.sh" "$stack" > second.log 2>&1 || { cat second.log; fail "re-run exited non-zero"; }
    grep -q '  wrote:' second.log && fail "re-run wrote a file (must never clobber)"
    [ "$before" = "$(snapshot)" ] || fail "re-run changed the tree"
    echo "ok [$stack]"
  )
  rm -rf "$dir"
done

# TS with its own Prettier config: a second config would compete with it, so init must not
# place one.
if [[ " ${STACKS[*]} " == *" ts "* ]]; then
  stack="ts, own prettier config"
  dir="$(mktemp -d)"
  (
    cd "$dir"
    git init -q
    printf '{"name":"smoke","version":"0.0.0","private":true,"prettier":{"semi":false}}
' > package.json
    bash "$ROOT/scripts/foundry-init.sh" ts > init.log 2>&1 || { cat init.log; fail "init exited non-zero"; }
    [ ! -e .prettierrc.json ] || fail ".prettierrc.json placed although package.json configures prettier"
    echo "ok [ts, own prettier config]"
  )
  rm -rf "$dir"
fi

# Python with its own ruff config: a ruff.toml would override pyproject's [tool.ruff], so
# init must not place the preset.
if [[ " ${STACKS[*]} " == *" python "* ]]; then
  dir="$(mktemp -d)"
  (
    cd "$dir"
    git init -q
    printf '[tool.ruff]\nline-length = 100\n' > pyproject.toml
    bash "$ROOT/scripts/foundry-init.sh" python > init.log 2>&1 || { cat init.log; fail "init exited non-zero"; }
    [ ! -e ruff.toml ] || fail "ruff.toml placed although pyproject.toml configures ruff"
    echo "ok [python, own ruff config]"
  )
  rm -rf "$dir"
fi

# A ref that predates foundry-bump.yml: a caller pinned to it would fail every daily run,
# so init must leave it out and say how to add it.
if [[ " ${STACKS[*]} " == *" python "* ]]; then
  stack="python, ref without foundry-bump.yml"
  dir="$(mktemp -d)"
  old="$(mktemp -d)"
  (
    git -C "$ROOT" ls-files -z | (cd "$ROOT" && xargs -0 tar -cf -) | tar -xf - -C "$old"
    rm "$old/.github/workflows/foundry-bump.yml"
    cd "$dir"
    git init -q
    FOUNDRY_RAW="file://$old" bash "$ROOT/scripts/foundry-init.sh" python > init.log 2>&1 \
      || { cat init.log; fail "init exited non-zero"; }
    [ ! -e .github/workflows/foundry-bump.yml ] || fail "foundry-bump.yml pinned to a ref that lacks it"
    grep -q 'foundry-bump.yml' init.log || fail "init did not say why foundry-bump.yml was left out"
    echo "ok [$stack]"
  )
  rm -rf "$dir" "$old"
fi

# Monorepo: scaffold two packages into one repo; assert per-package assets land, the
# generated gate.yml wires both packages + the classifier + a bare gate-ok, and a
# re-run changes nothing.
stack="mono"
dir="$(mktemp -d)"
(
  cd "$dir"
  git init -q
  bash "$ROOT/scripts/foundry-init.sh" --mono java:backend ts:frontend > first.log 2>&1 \
    || { cat first.log; fail "mono init exited non-zero"; }

  expected=(backend/mise.toml frontend/mise.toml backend/.habit-hooks/config.toml
    frontend/.habit-hooks/config.toml backend/pmd/ruleset.xml frontend/tsconfig.json
    .gitleaks.toml renovate.json
    .github/workflows/gate.yml .github/workflows/security.yml
    .github/workflows/ratchet.yml .github/workflows/bootstrap.yml .github/workflows/foundry-bump.yml)
  for f in "${expected[@]}"; do [ -s "$f" ] || fail "missing or empty: $f"; done
  for needle in 'working_directory: "backend"' 'working_directory: "frontend"'; do
    grep -qF "$needle" .github/workflows/foundry-bump.yml || fail "mono foundry-bump.yml missing: $needle"
  done

  check_layout backend/mise.toml java
  check_layout frontend/mise.toml ts

  g=.github/workflows/gate.yml
  for needle in 'changes.yml@v0.0.0-smoke' 'working_directory: backend' \
    'working_directory: frontend' "contains(fromJSON(needs.changes.outputs.changes), 'backend')" \
    'gate-ok:' 'toJSON(needs)'; do
    grep -qF "$needle" "$g" || fail "mono gate.yml missing: $needle"
  done

  python3 - <<'PY' || fail "a generated mono config does not parse"
import tomllib
for f in ("backend/mise.toml", "frontend/mise.toml", "backend/.habit-hooks/config.toml"):
    tomllib.load(open(f, "rb"))
PY

  if command -v "$ACTIONLINT" > /dev/null 2>&1; then
    "$ACTIONLINT" -shellcheck= .github/workflows/*.yml || fail "mono workflows fail actionlint"
  fi

  before="$(snapshot)"
  bash "$ROOT/scripts/foundry-init.sh" --mono java:backend ts:frontend > second.log 2>&1 \
    || { cat second.log; fail "mono re-run exited non-zero"; }
  grep -q '  wrote:' second.log && fail "mono re-run wrote a file (must never clobber)"
  [ "$before" = "$(snapshot)" ] || fail "mono re-run changed the tree"
  echo "ok [mono]"
)
rm -rf "$dir"
