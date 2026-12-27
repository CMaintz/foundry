"""scripts/foundry-bump-pr: the PR side of the daily Foundry pin bump.

origin is a local bare repo and `gh` a fake that serves PRs from a file and logs what it is
asked to do, so nothing touches GitHub. A wrong decision here opens a duplicate PR every
day, reopens a bump a human closed, strands a pushed branch with no PR, or leaves stale
bumps open beside the newest one.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "foundry-bump-pr"
BASH = shutil.which("bash") or "bash"

FAKE_GH = r"""#!/bin/sh
# PRs live in $FAKE_PRS as "<number> <headRefName> <state>" lines; every call is logged.
printf '%s\n' "$*" >> "$FAKE_LOG"
case "$1 $2" in
  "pr list")
    head="" state=open
    while [ $# -gt 0 ]; do
      case "$1" in --head) head="$2"; shift 2 ;; --state) state="$2"; shift 2 ;; *) shift ;; esac
    done
    while read -r n h s; do
      [ -n "$n" ] || continue
      [ -z "$head" ] || [ "$h" = "$head" ] || continue
      [ "$state" = all ] || [ "$s" = "$state" ] || continue
      if [ -n "$head" ]; then echo "$n"; else echo "$n $h"; fi
    done < "$FAKE_PRS"
    ;;
  "pr create") echo "https://github.test/o/r/pull/99" ;;
  "pr close") ;;
  "api /users/"*) echo 123 ;;
esac
"""


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(origin), str(work))
    (work / "pkg").mkdir()
    for p in (work / "mise.toml", work / "pkg" / "mise.toml"):
        p.write_text('FOUNDRY_SCRIPTS_REF = "v2.14.0"\n', encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "init")
    git(work, "push", "-q", "origin", "main")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH, encoding="utf-8", newline="\n")
    (bin_dir / "gh").chmod(0o755)
    prs, log = tmp_path / "prs", tmp_path / "gh.log"
    prs.write_text("", encoding="utf-8")
    log.write_text("", encoding="utf-8")
    env = {**os.environ, "FAKE_PRS": str(prs), "FAKE_LOG": str(log), "APP_SLUG": "",
           "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}

    class Repo:
        def __init__(self):
            self.work, self.origin, self.prs = work, origin, prs

        def open_prs(self, text):
            # LF only: the fake reads it with `read`, and a CR would ride on the state field.
            prs.write_text(text, encoding="utf-8", newline="\n")

        def bump(self, wd="."):
            (work / wd / "mise.toml").write_text('FOUNDRY_SCRIPTS_REF = "v2.15.0"\n', encoding="utf-8")
            return subprocess.run([BASH, str(SCRIPT), "v2.15.0", wd, "main"], cwd=work, env=env,
                                  capture_output=True, text=True)

        def gh_calls(self, verb):
            return [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.startswith(verb)]

        def remote_head(self, branch):
            out = git(work, "ls-remote", "--heads", "origin", branch)
            return out.split()[0] if out else None

    return Repo()


def test_new_release_is_pushed_and_opened(repo):
    r = repo.bump()
    assert r.returncode == 0, r.stderr
    assert repo.remote_head("chore/foundry-scripts-v2.15.0")
    shown = git(repo.work, "show", "origin/chore/foundry-scripts-v2.15.0:mise.toml")
    assert "v2.15.0" in shown
    [create] = repo.gh_calls("pr create")
    assert "--head chore/foundry-scripts-v2.15.0" in create and "--base main" in create


def test_package_bump_gets_its_own_branch(repo):
    assert repo.bump("pkg").returncode == 0
    assert repo.remote_head("chore/foundry-scripts-v2.15.0-pkg")
    assert not repo.remote_head("chore/foundry-scripts-v2.15.0")


@pytest.mark.parametrize("state", ["open", "closed", "merged"])
def test_a_release_already_offered_is_not_offered_again(repo, state):
    repo.open_prs(f"7 chore/foundry-scripts-v2.15.0 {state}\n")
    r = repo.bump()
    assert r.returncode == 0, r.stderr
    assert repo.gh_calls("pr create") == []
    assert not repo.remote_head("chore/foundry-scripts-v2.15.0")


def test_pushed_branch_without_a_pr_gets_its_pr(repo):
    # A run that pushed and then failed to open the PR must not strand the bump forever.
    git(repo.work, "push", "-q", "origin", "main:chore/foundry-scripts-v2.15.0")
    before = repo.remote_head("chore/foundry-scripts-v2.15.0")
    r = repo.bump()
    assert r.returncode == 0, r.stderr
    assert len(repo.gh_calls("pr create")) == 1
    assert repo.remote_head("chore/foundry-scripts-v2.15.0") == before


def test_older_open_bump_for_the_same_package_is_superseded(repo):
    repo.open_prs(
        "5 chore/foundry-scripts-v2.14.1 open\n"
        "6 chore/foundry-scripts-v2.14.1-pkg open\n"
        "8 feat/unrelated open\n",
    )
    assert repo.bump().returncode == 0
    closes = repo.gh_calls("pr close")
    assert [c.split()[2] for c in closes] == ["5"]
    assert "https://github.test/o/r/pull/99" in closes[0]


def test_package_bump_supersedes_only_that_package(repo):
    repo.open_prs(
        "5 chore/foundry-scripts-v2.14.1 open\n"
        "6 chore/foundry-scripts-v2.14.1-pkg open\n",
    )
    assert repo.bump("pkg").returncode == 0
    assert [c.split()[2] for c in repo.gh_calls("pr close")] == ["6"]
