# Migrating a repo to the foundry-task layout

For repos scaffolded at v2.14.0 or earlier, whose `mise.toml` still carries the full body of
every verb. On the new layout the bodies come from `foundry-task`, fetched and sha256-checked
at `FOUNDRY_SCRIPTS_REF` like the other Foundry scripts, and the `mise.toml` keeps one `run`
line per task plus its pins and env. From then on a fix to a body reaches the repo through a
pin bump that the scaffolded `foundry-bump` workflow opens on its own, and ruleset-guard lets
that bump through without a label.

Do this once per repo, on the first Foundry release that ships `foundry-task` (call it
`<tag>`).

## Steps

1. **Find your customisations.** Diff your `mise.toml` against the template you were
   scaffolded from, at the ref your file pins:

   ```bash
   ref=$(sed -n 's/^FOUNDRY_SCRIPTS_REF = "\(.*\)"$/\1/p' mise.toml)
   diff <(curl -fsSL "https://raw.githubusercontent.com/CMaintz/foundry/$ref/mise/<stack>.toml") mise.toml
   ```

   What shows up is yours: usually `[tools]` pins, maybe an `[env]` value, sometimes a task
   you rewrote (a framework `typecheck`, a monorepo `spotbugs`).

2. **Start from the new template.** Replace `mise.toml` with `mise/<stack>.toml` at `<tag>`
   and re-apply the differences from step 1. Pins and env go back as they were. A task you
   rewrote keeps your body: put your commands back in its `run` in place of the
   `foundry-task` line. That task then stops receiving upstream fixes, so keep only the ones
   you really changed. Do not edit the `FOUNDRY_SCRIPTS_REF` line or the sha256 lines; they
   come from the template at `<tag>` as they are.

3. **Add the bump workflow.** Re-run the scaffolder at the tag. It never overwrites a file,
   so it only adds what is missing, here `.github/workflows/foundry-bump.yml`:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/CMaintz/foundry/<tag>/scripts/foundry-init.sh \
     | FOUNDRY_REF=<tag> bash -s -- <stack> [working_dir]
   ```

   It calls the reusable `foundry-bump.yml` daily; pass `app_client_id` and
   `app_private_key` as for `bootstrap.yml` if you want its PRs' checks to run without an
   approval.

4. **Run it.** `mise install` fetches the new scripts, then `mise run gate`. Every verb
   should give the same result as before the move.

5. **Open the PR with the `ruleset-change` label.** This one PR changes `mise.toml` beyond
   the pin and adds a workflow that has `pull-requests: write`, so both ruleset-guard checks
   want a human on record. Later bump PRs need no label.

## What changes in behaviour

- ts `fix` picks up the eslint baseline prune fix (#169): repos on v2.14.0 still run the old
  body, whose stale-suppression exit stopped the prune.
- `smells` on ts, java, php and dotnet always runs through `foundry-smells`, which writes
  per-smell counts for `loop-report`. The gate decision is the same.
- Every task that runs `foundry-task` depends on `setup:foundry-scripts`, so the cached
  scripts are re-verified before any task runs, not only before `gate`.

Nothing else should differ. If a verb gives a different result, treat it as a bug in the
template or in `foundry-task`, not as something to adjust around.

## Worked example: kit-triage

kit-triage (ts) differed from the v2.14.0 template in two lines, `node = "22.23.4"` and
`gitleaks = "8.30.1"`. Its migration is the ts template at `<tag>` with those two lines put
back. On a copy, `mise run gate` passed before and after with the same exit code for every
verb, and changed-scope lint, a deliberately unformatted file and a planted key gave the same
exit codes and output on both layouts.
