"""Tests for the changed-scope checks in the stack bodies, run from a monorepo package.

A package-level mise.toml runs its tasks from the package dir, so the file lists these
checks build must be relative to it. Each test runs scripts/foundry-task in a throwaway
repo and stubs the linters with scripts that record the paths they were handed; `mise`
is stubbed too, so the nested `mise run smells` is recorded rather than run.
"""

import os
import shutil
import subprocess
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent / "scripts" / "foundry-task"


def git(repo, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def write(repo, files):
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def monorepo(tmp_path, base, change):
    """A repo whose last commit applies `change` on top of `base`; returns (repo, base sha)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    write(repo, base)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    sha = git(repo, "rev-parse", "HEAD")
    write(repo, change)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    return repo, sha


def run_stubbed(tmp_path, stack, task, cwd, tools, env):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in tools:
        stub = bin_dir / tool
        stub.write_text(f'#!/bin/sh\nprintf \'%s\\n\' "$@" >> "{(tmp_path / tool).as_posix()}"\n', encoding="utf-8")
        stub.chmod(0o755)
    # A None value unsets that variable for the run.
    env = {k: v for k, v in {**os.environ, **env}.items() if v is not None}
    env |= {"FOUNDRY_STACK": stack, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run([shutil.which("sh"), str(TASK), task], cwd=cwd, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return {t: (tmp_path / t).read_text(encoding="utf-8").splitlines() if (tmp_path / t).exists() else [] for t in tools}


def test_ts_lint_hands_package_relative_paths_to_eslint_and_prettier(tmp_path):
    repo, base = monorepo(
        tmp_path,
        {"pkg/src/a.ts": "a\n", "other/src/b.ts": "b\n"},
        {"pkg/src/a.ts": "a2\n", "pkg/src/my file.ts": "c\n", "pkg/README.md": "r\n", "other/src/b.ts": "b2\n"},
    )
    write(repo, {"pkg/src/new.ts": "n\n"})
    calls = run_stubbed(tmp_path, "ts", "lint", repo / "pkg", ["eslint", "prettier", "mise"], {"FOUNDRY_SINCE": base})
    assert calls["eslint"] == ["src/a.ts", "src/my file.ts", "src/new.ts"]
    assert calls["prettier"] == ["--check", "--ignore-unknown", "README.md", "src/a.ts", "src/my file.ts", "src/new.ts"]
    assert calls["mise"] == ["run", "smells"]


def test_ts_whole_tree_lint_still_runs_smells(tmp_path):
    # The whole-tree branch ends its step with `exit 0`; that must end the eslint/prettier
    # step only, or CI (FOUNDRY_SINCE unset) would never check structural smells.
    repo, _ = monorepo(tmp_path, {"src/a.ts": "a\n"}, {"src/a.ts": "a2\n"})
    calls = run_stubbed(tmp_path, "ts", "lint", repo, ["eslint", "prettier", "mise"], {"FOUNDRY_SINCE": None})
    assert calls["eslint"] == ["."]
    assert calls["prettier"] == ["--check", "."]
    assert calls["mise"] == ["run", "smells"]


def test_java_novar_checks_changed_main_java_in_a_package(tmp_path):
    repo, base = monorepo(
        tmp_path,
        {"svc/src/main/java/A.java": "class A {}\n"},
        {"svc/src/main/java/A.java": "class A { void f() {} }\n", "svc/src/test/java/T.java": "class T {}\n"},
    )
    calls = run_stubbed(tmp_path, "java", "novar", repo / "svc", ["pmd"], {"FOUNDRY_BASE_REF": base})
    assert "-d=src/main/java/A.java" in calls["pmd"]
    assert not any("test/java" in a for a in calls["pmd"])
