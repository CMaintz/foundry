# Migrating a repo to the foundry-task layout

For repos scaffolded at v2.14.0 or earlier, whose `mise.toml` still carries the full body of
every verb. On the new layout the bodies come from `foundry-task`, fetched and sha256-checked
at `FOUNDRY_SCRIPTS_REF` like the other Foundry scripts, and the `mise.toml` keeps one `run`
line per task plus its pins and env. From then on a fix to a body reaches the repo through a
pin bump that the scaffolded `foundry-bump` workflow opens on its own, and that needs no label.

Do this once per repo, on the first Foundry release that ships `foundry-task` (call it
`<tag>`). Take the template from that tag, not from `main`: until the release is cut,
`main`'s templates list `foundry-task` while still pinned to v2.14.0, which does not have
it, and `setup:foundry-scripts` stops with "foundry-task not found at v2.14.0: the pin
predates it". In a monorepo, do steps 1, 2 and 4 for each package's `mise.toml`.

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

3. **Add the bump workflow** as `.github/workflows/foundry-bump.yml` (what `foundry-init`
   writes for a new repo; one job per package in a monorepo). Don't re-run `foundry-init` on
   an established repo for this: it would also restore presets you removed and touch repo
   settings.

   ```yaml
   name: foundry-bump
   on:
     workflow_dispatch: {}
     schedule:
       - cron: '30 6 * * *'   # daily: one PR per new Foundry release, none when current
   jobs:
     bump:
       uses: CMaintz/foundry/.github/workflows/foundry-bump.yml@<tag>
       with:
         working_directory: "."
       permissions: { contents: write, pull-requests: write }
   ```

   In a monorepo, add one job per package (`bump-<package>`, each with its
   `working_directory`). Pass `app_client_id` and `app_private_key` as for `bootstrap.yml`
   if you want its PRs' checks to run without an approval. While in `.github/workflows/`,
   move the `@ref` of the `security.yml`, `gate.yml`, `ratchet.yml` and `bootstrap.yml`
   callers to `<tag>` as well, so ruleset-guard knows the `pin-bump` check.

4. **Run it.** `mise install` fetches the new scripts, then `mise run gate`. Every verb
   should give the same result as before the move.

5. **Open the PR with the `ruleset-change` label.** It adds a workflow with
   `pull-requests: write`, which ruleset-guard's workflow-approve check refuses without the
   label, and it rewrites `mise.toml`, which the bundled check reviews if the PR also touches
   source. Later bump PRs touch only the pin and need no label.

## What changes in behaviour

- ts `fix` picks up the eslint baseline prune fix (#169): repos on v2.14.0 still run the old
  body, whose stale-suppression exit stopped the prune.
- `smells` on ts, java, php and dotnet always runs through `foundry-smells`, which writes
  per-smell counts for `loop-report`. The gate decision is the same.
- java `setup:pmd` fails when the PMD download fails, and checks the zip against a sha256
  per `PMD_VERSION`. A repo pinning a PMD that foundry-task has no digest for sets
  `PMD_SHA256` in `[env]`.
- Every task that runs `foundry-task` depends on `setup:foundry-scripts`, so the cached
  scripts are re-verified before any task runs, not only before `gate`.

Nothing else should differ. If a verb gives a different result, treat it as a bug in the
template or in `foundry-task`, not as something to adjust around.

## Worked example: kit-triage

This ran against fake releases, not GitHub: a local copy of Foundry with two tags cut by
`cut-release.sh`'s pin step, served over `file://` by pointing the copy's `base=` line at
them. kit-triage (ts) differed from the v2.14.0 template in two lines, `node = "22.23.4"` and
`gitleaks = "8.30.1"`. Its migration is the ts template at `<tag>` with those two lines put
back. On a copy, `mise run gate` passed before and after with the same exit code for every
verb, and changed-scope lint, a deliberately unformatted file and a planted key gave the same
exit codes and output on both layouts. With a snooze baseline seeded and a smelly file
planted, `mise run smells` failed with the same findings on both.
