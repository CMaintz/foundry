# FEATURES - the canonical inventory

**Purpose.** One place listing everything Foundry provides, so that when a feature
is built or improved *inside a consumer repo* (e.g. AutoApplicant), it's obvious
what should come back here. If a capability isn't in this list, it either doesn't
exist yet or it hasn't been backported - both are actionable.

## Backport discipline

**Every change that is not language-specific gets backported to foundry (or the
shared preset) the same day it's proven in a consumer repo.** Language-specific
details (a Spring version override, an app's Docker publish) stay in the consumer.
Everything else - a workflow pattern, a guard fix, a feedback improvement, a hook,
a preset tweak - is Foundry's and belongs here. When in doubt, backport: the cost
of a duplicated line in foundry is far less than the cost of drift.

Rule of thumb for "is it language-specific?": would a Kotlin repo and a React repo
both want it? If yes → foundry. If it names a single language's tool *as the
mechanism* (not just an example) → a per-language file (`mise/<lang>.toml`,
`presets/habit-hooks/<lang>.toml`), still in foundry.

## Reusable workflows (`.github/workflows/`)

**Public facades** (the CI API - pin these; they dispatch to the internals and expose one stable `*-ok` check each):

| Facade | Purpose |
|---|---|
| `gate.yml` | Dispatches by `stack` (ts/java/php/dotnet/python) to the per-stack language gate - the six verbs decomposed one-per-step + a structural-smells job (per-smell "what it means / fix toward" legend). Java adds an opt-in `spotbugs` job (no-`var` is folded into `lint`). |
| `security.yml` | Language-agnostic: secret scan (gitleaks) + `ruleset-guard` + diff-aware SAST (semgrep). |

**Internal reusables** (`_`-prefixed - implementation the facades call via nested local `uses:`; not the API): `_ts.yml` · `_java.yml` · `_php.yml` · `_dotnet.yml` · `_python.yml` (per-stack gates) · `_guards.yml` (secrets + ruleset-guard) · `_semgrep.yml` (SAST).

**Auxiliary reusables** (called directly, not behind a facade):

| Workflow | Purpose |
|---|---|
| `web.yml` | Max-file-length gate for HTML/CSS. |
| `bootstrap.yml` | Regenerate the habit-hooks snooze baseline on Linux (`--prune` to shrink), open a PR. |
| `foundry-bump.yml` | When Foundry has a newer `vX.Y.Z` tag than the repo's `FOUNDRY_SCRIPTS_REF`, rewrite the pin and its sha256 lines from Foundry's template at that tag (`scripts/foundry-bump`) and open one PR on a per-release branch (`scripts/foundry-bump-pr`): nothing when current or pinned to a SHA, branch or `vN`; no second PR for a release already offered, even one a human closed; a pushed branch with no PR gets its PR; an older open bump for the same package is closed with a link to the new one. Same optional GitHub App auth as `bootstrap.yml`. `foundry-init` scaffolds a daily caller. The PR touches only `mise.toml`, so it needs no label. |
| `ratchet-report.yml` | PR comment showing how the accepted-debt baselines moved. |
| `autofix.yml` | Label a PR `autofix` → runs `mise run fix`, commits + pushes the result. |
| `changes.yml` | Monorepo path classifier: given `packages` + `ignore_globs`, emits a JSON array of the packages a PR touched. Fail-safe (an unclassified path rebuilds everything; non-PR events build everything). See [Monorepo](#monorepo-one-repo-many-stacks). |
| `self-gate.yml` | `mise run gate` over foundry's own repo (root `mise.toml`: actionlint, shellcheck, typos, ruff, pytest, the Jev tests, gitleaks). A trigger, not reusable. |

## Monorepo: one repo, many stacks

A single-stack repo is one `foundry-init <stack>` scaffold. A monorepo is `foundry-init --mono <stack>:<dir> ...` (e.g. `--mono java:backend ts:frontend`): it scaffolds each package and generates exactly the workflow below - the `gate.yml` facade called once per package (each with its own `stack` + `working_directory`), gated by the `changes.yml` path classifier so a package builds only when it changed, and wrapped in one aggregate `gate-ok`. The template is here so you can read what it emits or hand-assemble it if you prefer:

```yaml
name: gate
on: { pull_request: {} }
jobs:
  changes:
    uses: CMaintz/foundry/.github/workflows/changes.yml@v2
    with:
      packages: "backend frontend"
      ignore_globs: |
        *.md
        docs/**
        */.habit-hooks/snooze.json
  backend:
    needs: changes
    if: contains(fromJSON(needs.changes.outputs.changes), 'backend')
    uses: CMaintz/foundry/.github/workflows/gate.yml@v2
    with: { stack: java, working_directory: backend, spotbugs: true }
  frontend:
    needs: changes
    if: contains(fromJSON(needs.changes.outputs.changes), 'frontend')
    uses: CMaintz/foundry/.github/workflows/gate.yml@v2
    with: { stack: ts, working_directory: frontend }
  gate-ok:   # the ONE required check for the whole repo (a bare `gate-ok`, no prefix)
    needs: [changes, backend, frontend]
    if: always()
    runs-on: ubuntu-latest
    steps:
      - name: Require every gate job to have passed
        env:
          RESULTS: ${{ toJSON(needs) }}
        run: |
          set -euo pipefail
          # Iterate over the needs context itself, so adding a package can't slip the
          # gate - every job in needs is checked. Skipped (path-filtered) is fine.
          bad="$(printf '%s' "$RESULTS" | jq -r 'to_entries[] | select(.value.result=="failure" or .value.result=="cancelled") | .key')"
          if [ -n "$bad" ]; then echo "::error::gate job(s) did not pass: $bad"; exit 1; fi
          echo "all gate jobs passed or were skipped"
```

Branch protection requires a single check named `gate-ok`, regardless of how many packages or stacks the repo grows. Note the name differs from the single-stack scaffold's `gate / gate-ok`: that prefixed form is how GitHub names a job reached *through* a reusable workflow (caller job `gate` -> nested `gate-ok`), whereas here `gate-ok` is a top-level job in your own workflow, so its check is the bare `gate-ok`. Require that, not the per-package `backend / gate-ok` / `frontend / gate-ok` the facade calls emit. Because a path-filtered package is *skipped* (not failed), `gate-ok`'s `if: always()` keeps it from stalling the merge, and because the aggregator iterates over the `needs` context itself (rather than a hand-listed set), a package added to `needs` can never silently escape the gate. `foundry-init --mono` generates all of this; to change the package set later, delete the generated `gate.yml` + `bootstrap.yml` (the scaffold never clobbers) and re-run `--mono` with the full set of pairs.

## mise verb templates (`mise/`)

`ts` · `java` · `php` · `kotlin` · `dotnet` · `python` - each exposes the six verbs
(`fix`/`lint`/`typecheck`/`test`/`audit`/`gate`), gate sequential. `java` also pins
**PMD** (which can't be a `[tools]` entry - JVM launcher + jars, no OS-tagged asset)
via a `setup:pmd` task + `postinstall` hook + `_.path`, so it's provisioned by
`mise install` and on PATH, local and CI alike - no manual install. `ts`'s `typecheck`
fails when there is no `tsconfig.json` (a framework checker would otherwise pass having
checked only its own file types), and type-checks Deno code (e.g. Supabase Edge
Functions) with `deno check` over `FOUNDRY_DENO_PATHS`; Deno code found with that unset
fails the verb instead of going unchecked.
`python` pins a full interpreter patch (Renovate reads a bare `3.12` as 3.12.0 and
proposes builds mise cannot verify) and builds the project `.venv` from `mise which
python`, so a system Python earlier on PATH (common under Git Bash on Windows) cannot
swap the version; the `.venv` stamp also covers the interpreter and the project's
manifests, so a changed pin or dependency list reinstalls. Its pytest/mypy/pip-audit/
deptry pins carry `# renovate:` comments the shared preset tracks.

## Presets (`presets/`)

| Preset | Purpose |
|---|---|
| `habit-hooks/{ts,java,php,kotlin,dotnet,python}.toml` | Structural-smell config per stack; tests excluded; Java names its tuned ruleset via `-R`. The TS preset turns off the plugin's `non-essential-comment` smell: it flags every comment, and telling a why-comment from a what-comment is Leash's rubric job, not a pattern check's. The TS sensors shell out to `knip`, `ts-morph` and `jscpd`, so `foundry-init` adds those to the repo's `devDependencies` (caret-pinned, Renovate-bumped); seeding a baseline before they are installed captures a missing-tool error instead of real findings. The `dotnet` sensor (`foundry-habit-hooks-dotnet`) wraps `dotnet build` with SonarAnalyzer.CSharp active and maps its structural warnings (S138/S1541/S3776/S107/S104) to smells; `foundry-init` scaffolds the SonarAnalyzer reference (Directory.Build.props, scoped to the sensor's build via `CodeAnalysisRuleSet` so `typecheck` never loads it) and a `.editorconfig` that leaves those five rules to the ratchet. |
| `habit-hooks/jscpd.json` | jscpd duplication-ignore list (the language-independent `generic` sensor reads it). Copied by `foundry-init` for the `ts` and `java` stacks. |
| `habit-hooks/java/guides/*.md` | Per-smell coaching (oversized-function, high-complexity, too-many-parameters, deep-nesting) - concrete "how to fix + don't game it" text that renders inline per finding, in-loop and CI. Drop into a repo's `.habit-hooks/java/guides/`. |
| `pmd/ruleset.xml` | Tuned Java ruleset (`ExcessiveParameterList` minimum 8). |
| `pmd/no-var.xml` | The no-`var` rule (diff-scoped in CI). |
| `lint/ruff.toml` | Default ruff hard gate for the `python` stack (pycodestyle, pyflakes, import order, pyupgrade, bugbear, simplify; line length 120). Leaves complexity, parameter count, function length and blind excepts to the habit-hooks python sensor, which ratchets them. `foundry-init` places it only when the repo has no ruff config, since a `ruff.toml` would override `[tool.ruff]` in pyproject. |
| `typecheck/tsconfig.json` | Strict, check-only tsconfig for the `ts` stack, including src, scripts and tests; notes on extending a framework's strict preset and keeping Deno code out. Copied by `foundry-init`. |
| `gitleaks.toml` | Secret-scan allowlist starting point. |
| `rules/catalog.toml` + `rules/matchers.toml` | The rule rationale catalog: for each check Foundry turns on or adds (ruleset-guard and its labels, the baseline ratchets including the architecture and flaky-quarantine baselines, habit-hooks smells Foundry tunes or coaches, jscpd, coverage floor, npm-audit-ratchet, gitleaks, commitlint, the `presets/lint` rules), why it exists, the sanctioned fix, and whether a suppression is ever acceptable (`never` / `with-label` / `inline-with-reason`). Every `why` comes from this repo's own docs and says so where the repo records none. The matchers are a per-tool regex table mapping a failing verb's output lines to catalog ids. `tests/test_foundry_explain.py` fails when a rule Foundry enables in a preset has no entry, or a matcher points at a missing one. Cached for consumers by `setup:foundry-scripts`. |
| `renovate.json` | Dependency-update automation - the update path the pin-everything rule needs. `foundry-init` scaffolds a two-line repo config that extends this preset, so the policy stays a single source of truth here. Batched to stay quiet: monthly (the 1st, early morning), every non-major update (minor, patch, digest, pin) across all managers - Actions and mise included - lands in one "all non-major dependencies" PR; majors wait on the Dependency Dashboard and open a PR only when ticked there (Actions and mise majors grouped per manager); lock file maintenance is monthly; security fixes (GitHub alerts and OSV) skip the schedule, the group, the approval and the 7-day hold; Foundry's reusable-workflow refs bump any time and automerge (a major waits for a human); `FOUNDRY_SCRIPTS_REF` is deliberately untracked, since Renovate cannot compute the script digests a bump needs. Dependency Dashboard on, no other automerge. A regex manager tracks any `mise.toml` pin with a `# renovate: datasource=<ds> depName=<name>` comment above it. |
| `code-standards.md` | Agent-facing clean-code standard (functions do one thing / SRP), tied to the deterministic smells. `@`-include into AGENTS.md/CLAUDE.md. |
| `collaboration.md` | Agent-facing working discipline - branch hygiene for parallel sessions (own branch off `origin/main`, one branch→one PR, rebase not merge). `@`-include into AGENTS.md/CLAUDE.md. |
| `agent-loop.md` | Agent-facing working *loop* - observe (run the oracle) → diagnose the real cause → act → verify/self-critique → repeat until green *and* honest → fresh-context sub-agent review (self-critique isn't review); tiered in-loop/pre-push/CI; never game the metric. `@`-include into AGENTS.md/CLAUDE.md. |
| `ticket-schema.md` | The GitHub-Issue ticket the `feature` driver + `repo-align` claim - intent, acceptance-criteria checklist, scope, pointers; `agent:ready`/`working`/`blocked` label state machine. The checklist is what `verify` and spec-review walk. |
| `ISSUE_TEMPLATE/agent-feature.yml` | GitHub issue form enforcing the ticket schema (required fields; applies only `enhancement`, since `agent:ready` is a maintainer's call after review). Copy to a consumer's `.github/ISSUE_TEMPLATE/`. |

## Scripts (`scripts/`)

- `ruleset_guard.py` - per-entry, tightening-aware anti-gaming check. Covers ratchet baseline files (eslint-suppressions/snooze/arch stores/coverage manifest) AND, via the `inline` kind, in-source suppression directives, test-skips and config demotions counted tree-wide at base vs head (`eslint-disable`, `@ts-ignore`, `@SuppressWarnings`, `# noqa`, `#pragma warning disable`, coverage-exclusion, `.skip`/`.only`, editorconfig `severity = none/suggestion`, tsconfig `"strict": false`, csproj `<NoWarn>`). The `tests` kind also flags a net drop in uncommented test declarations across the changed test files (deleted or commented out; a split or move nets out), inverse-ratcheted; the coverage floor backstops weaker-but-present tests. The `pin-bump` kind, run on a `mise.toml` change bundled with source, passes a change that only moves `FOUNDRY_SCRIPTS_REF` forward to a Foundry release tag with exactly the sha256 lines of Foundry's template for its `FOUNDRY_STACK` at that tag, fetched from Foundry's `refs/tags/` (any other edit, an older tag or a failed fetch still needs `ruleset-change`). The security/ratchet reusable workflows fetch this script from foundry at their own pinned ref (not a committed copy), so it can never drift from the workflow version that runs it.
- `prettier-config.mjs` - writes a `.prettierrc.json` for a `ts` package that has no Prettier config, so the first `mise run fix` does not restyle the repo to Prettier's defaults. It infers `printWidth` (80/100/120), `semi`, `singleQuote`, indentation and `trailingComma` from the existing JS/TS, plus a `.jsonc` no-trailing-comma override; with no code yet it writes `{}`. Never touches a repo that already configures Prettier (any rc file, `prettier.config.*`, or a `prettier` key in package.json). `foundry-init` runs it; `--print` shows what it would infer.
- `foundry-task <task>` - the bodies of every template's verbs and auxiliary tasks (`fix`, `lint`, `smells`, `typecheck`, `test`, `audit`, `setup:habit-hooks`, `test:flaky`, and per stack `arch`, `novar`, `setup:pmd`, `setup:pytools`), picked by `FOUNDRY_STACK` from the repo's `mise.toml`. The template keeps one `run` line per task that calls it by its cache path, plus the tool pins and env the bodies read, so a fix to a body reaches every repo with a `FOUNDRY_SCRIPTS_REF` bump instead of a hand edit per repo. A task is a list of steps in one table that both the dispatch and `--list` read; each step runs in its own subshell, so an `exit 0` or `exec` ends that step only. `foundry-task --list` prints a stack's tasks; an unknown task or stack exits 2. A script it calls that is missing from the cache fails as "Foundry scripts not provisioned". `setup:pmd` checks the PMD zip against a sha256 per `PMD_VERSION` (or `PMD_SHA256`) and fails on a failed download. Cached and sha256-verified by `setup:foundry-scripts`, and every task that calls it depends on that task, so the script is verified before it runs.
- `npm-audit-ratchet.mjs` - ratcheted `npm audit` for the ts `audit` verb: fails on any critical not in `.audit-allowlist.json` and on stale entries, so accepted CVE debt can only shrink (npm audit has no native per-advisory ignore). Degrades to plain `npm audit --audit-level=critical` with no allowlist. Reads the report from stdin. Along with `foundry-verb-wrap` and `foundry-flaky`, it is cached at a pinned ref, sha256-verified on every run, by the mise template's `setup:foundry-scripts` task (not copied into the consumer).
- `foundry-explain` - prints a rule's catalog entry (`foundry-explain eslint:max-len`), `--list`s the ids, explains the rules the most recent failing verb matched (`--last`, from the telemetry), or maps pasted output to ids (`--match`); `--json` for tools. When foundry-explain and a Python 3.11+ are present, `foundry-verb-wrap` tees each verb's stdout and stderr through FIFOs (still live, each on its own stream, exit code unchanged; a child the verb leaves holding them open is cut off 3s after it exits, so the gate cannot hang) and, on a failure, prints one `why: foundry-explain <id>` line per matched rule and records the ids as `rules` in the telemetry line; unmatched failures print nothing extra, and `FOUNDRY_EXPLAIN=0` turns the tee off. Without foundry-explain or that Python the verb runs untouched, exactly as before. Cached by `setup:foundry-scripts` with its catalog, which the template now fetches by repo path as well as by script name.
- `codemap-check` - advisory drift check for the `codemap` skill's `docs/codemap/*.md` (citation grammar: cmaintz-skills `plugins/foundry/skills/codemap/FORMAT.md`). Every cited path must be tracked by git and every dotted segment of a `path#Symbol` must appear as a whole word in that file; a broken citation prints as `file:line citation reason` and exits 1. Also prints, per slice, how many commits since its `sha:` touched the files it cites (never gating). Run by the `codemap:check` auxiliary task in every mise template, not by `gate` or `lint`, and cached by `setup:foundry-scripts` alongside the gate scripts.
- `foundry-smells <habit-hooks-binary> [args]` - runs the habit-hooks smell pipeline (`habit-sensors | habit-mapper`) explicitly so it can tee the sensor JSON once and write de-duplicated, post-snooze per-smell counts to `$FOUNDRY_SMELLS`; `foundry-verb-wrap` folds that into the `lint` telemetry line's `smells` field, giving `loop-report` a convergence signal. The gate decision is unchanged (exit = `mapper.rc or sensors.rc`, coaching and stderr pass through); sidecar writing is best-effort. The ts/java/php/dotnet `smells` bodies call it, and it is cached by `setup:foundry-scripts` like the other gate scripts.
- `foundry-bump <mise.toml>` - moves the pin to Foundry's newest release tag and copies that tag's sha256 lines for the file's `FOUNDRY_STACK`, changing nothing else; prints the tag, or nothing when current. Refuses (exit 2, file untouched) a file without `FOUNDRY_STACK` or an unreachable Foundry. Reads the pin through `ruleset_guard.py`, so the writer and the guard that checks its output share one parser.
- `cut-release.sh` - cut a release in one deterministic command (version from the latest tag → CHANGELOG from conventional commits since it → pin every template's `FOUNDRY_SCRIPTS_REF` and script sha256 lines to the new tag → tag + push → GitHub release → advance the `vN` alias; refuses a non-major bump on a breaking commit). Replaced release-please. Run locally on a clean `main`.
- `foundry-init.sh` - one-shot repo scaffold.
- `setup-labels.sh` - create the GitHub labels the workflows + ticket state machine need (agent:ready/working/blocked, enhancement, align, ruleset-change, autofix). Idempotent; run by `foundry-init`.
- `jev/` - the **advisory** Jev layer: `client.mjs` (provider port, re-exporting the vendored [`@cmaintz/jev-core`](https://www.npmjs.com/package/@cmaintz/jev-core); refresh with `vendor-jev-core.sh <version>`), `route.mjs` (pure routing/triage core), and `review.mjs` (runnable review pre-filter: `node scripts/jev/review.mjs [baseRef]` prints per-file `{review, lens, reason}` routing JSON). Near-free System-One decisions on the **proposer** side only: which diff hunks warrant deep review and on which lens. Opt-in via `JEV_API_KEY` (+ `JEV_PROVIDER`/`JEV_MODEL`/`TYPESAFE_AI_BASE_URL`); absent key ⇒ every caller fails open to current behavior (review all). **Never in the deterministic gate** - the gate may test Jev code, never call Jev for a verdict: `boundary.test.mjs` reds the build if a gate workflow or mise verb (the root `mise.toml` included) runs a Jev script or calls a Jev-backed Leash command (`leash check|audit|hook|calibrate|bench...`; the deterministic `leash guard` stays allowed), while running Jev's own tests (`node --test` over `*.test.mjs` paths) stays allowed; foundry's own `mise run test` runs the suite (`node --test scripts/jev/*.test.mjs`). The non-secret knobs have a commented home in every mise template's `[env]` block (the "Jev (advisory layer)" group: `JEV_PROVIDER`, `JEV_MODEL`, `TYPESAFE_AI_BASE_URL`, `JEV_REVIEW_MIN_FILES`, and the downstream `JEV_TOOLCALL_TRIAGE` / `JEV_FEATURE_PRECHECK` / `LEASH_ENABLED` hook toggles, the last for cmaintz-skills' `leash.sh` adapter); the key itself stays in the shell, never in committed config.

## Agent half - `cmaintz-skills`

- **Skills:** `ship`, `review`, `repo-align`, `foundry-secret`, `feature` (backlog-driven
  driver: claim a ticket → isolated worktree → bounded gate-fix loop → behavioural
  verify → `ship`; `/feature <ref>` supervised or `/feature` puller, `/loop /feature`
  for semi-auto. See `designs/backlog-feature-driver.md`).
- **Hooks:** `habit-hooks-guard` (Stop, smells), `auto-format` (PostToolUse, per-edit
  prettier/eslint), `format-java-stop` (Stop, ratcheted Spotless),
  `typecheck-stop` (Stop, type errors), `guard-generated-files` (PreToolUse, blocks hand-editing snooze/suppressions), `guard-pr-create` (PreToolUse, forces PRs through `foundry-ship-pr`), `pre-push` (git hook). All portable sh.
- **Plugin scripts:** `foundry-ship-pr` (the one sanctioned create path: draft PR + non-blocking CI watch + mark-ready-on-green), `foundry-pr-report` (one-shot PR check verdict with failing-step logs), `foundry-loop-report` (offline verb-telemetry summariser). Agent-only, so they live with the skills instead of being vendored; skills resolve them via the braced `${CLAUDE_PLUGIN_ROOT}`, which Claude Code substitutes inline at skill load.

## Cross-cutting mechanisms

- **Deterministic oracle / probabilistic proposer** - the gate decides; the model proposes.
- **Ratcheting** - baselines that may only shrink (ESLint suppressions, snooze, coverage floors, Spotless/Semgrep/PMD diff-scoping).
- **`ruleset-guard`** - loosening the gate needs a label (`ruleset-change` for a baseline/threshold change, `suppression` for the rest) plus a reason in the PR body, and the label counts only when applied after the latest push (a later push voids it until a human re-applies it). Surfaces: a source+ruleset PR that loosens a baseline file, and (on every PR) an ADDED in-source suppression / config demotion or a DELETED test, which no baseline file would ever show. Merge-base-scoped so a stale base can't false-flag; shrink-only, so removing a suppression, adding a test, or tightening a rule always passes.
- **Placement triad** - in-loop (hooks) / pre-push (`/ship`, git pre-push) / CI, one rule set, no drift.
- **CI split + branch protection** - gate/quality/security/deploy/bootstrap; the gotchas and the path-filter+aggregate pattern live in [OVERVIEW.md](./OVERVIEW.md) §13.
