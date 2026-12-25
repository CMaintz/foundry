"""Tests for the ts template's `fix` task and the ESLint suppressions baseline it prunes.

ESLint's --prune-suppressions writes eslint-suppressions.json in its own layout, without a
final newline, and creates the file when it is missing; other runs exit 2 while the
baseline holds a stale entry. Each test runs the task's commands with bash in a throwaway
dir, stopping at the first failure as mise does, with eslint and prettier stubbed: the
eslint stub behaves as ESLint does, and both stubs log their calls to one file, in order.
"""

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

MISE = Path(__file__).resolve().parent.parent / "mise"
BASELINE = "eslint-suppressions.json"

ESLINT = """#!/bin/sh
echo "eslint $*" >> "$CALLS"
case " $* " in
  *" --prune-suppressions "*) printf '{\\n}' > eslint-suppressions.json ;;
  *" --pass-on-unpruned-suppressions "*) ;;
  *) [ -f eslint-suppressions.json ] && exit 2 ;;
esac
exit 0
"""
PRETTIER = """#!/bin/sh
echo "prettier $*" >> "$CALLS"
"""


def run_fix(tmp_path, files):
    repo = tmp_path / "repo"
    repo.mkdir()
    for rel, text in files.items():
        (repo / rel).write_text(text, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {"eslint": ESLINT, "prettier": PRETTIER}.items():
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    calls = tmp_path / "calls"
    env = {**os.environ, "CALLS": calls.as_posix(), "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    run = tomllib.loads((MISE / "ts.toml").read_text(encoding="utf-8"))["tasks"]["fix"]["run"]
    for cmd in run if isinstance(run, list) else [run]:
        r = subprocess.run([shutil.which("bash"), "-c", cmd], cwd=repo, env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
    return repo, calls.read_text(encoding="utf-8").splitlines()


def test_fix_formats_the_baseline_after_pruning_it(tmp_path):
    _, calls = run_fix(tmp_path, {BASELINE: '{\n  "a.ts": {}\n}\n'})
    prune = calls.index("eslint . --prune-suppressions")
    assert any(c.startswith("prettier --write") and BASELINE in c for c in calls[prune + 1 :]), calls


def test_fix_does_not_create_a_baseline_the_repo_never_had(tmp_path):
    repo, _ = run_fix(tmp_path, {"a.ts": "export const a = 1;\n"})
    assert not (repo / BASELINE).exists()
