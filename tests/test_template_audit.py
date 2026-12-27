"""Tests for the secret scan every stack's `audit` body runs (`foundry-task audit`).

scripts/foundry-task runs in a throwaway git repo with the stack's dependency auditor
stubbed to pass, so what is asserted is what a consumer's `mise run audit` does. gitleaks
comes from foundry's own [tools] pin.
"""

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TASK = ROOT / "scripts" / "foundry-task"
TEMPLATES = sorted((ROOT / "mise").glob("*.toml"))
# The dependency half of each stack's audit, stubbed so only the secret scan decides.
AUDITORS = ["npm", "node", "pip-audit", "composer", "osv-scanner", "dotnet"]
# Built at runtime so foundry's own history scan never sees a literal key.
LEAK = 'aws_key = "' + "AKIA" + "QWERTYUIOPASDFGH" + '"\n'


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def write(repo, rel, text):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.fixture
def stubs(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in AUDITORS:
        (bin_dir / tool).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (bin_dir / tool).chmod(0o755)
    return bin_dir


def audit(cwd, stubs, stack="ts"):
    env = {**os.environ, "FOUNDRY_STACK": stack, "FOUNDRY_SCRIPTS_REF": "v0.0.0-test",
           "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run([shutil.which("sh"), str(TASK), "audit"], cwd=cwd, env=env, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    write(repo, ".gitignore", ".venv/\n")
    write(repo, "src/app.txt", "clean\n")
    # The JVM stacks call ./gradlew by relative path.
    write(repo, "gradlew", "#!/bin/sh\nexit 0\n")
    (repo / "gradlew").chmod(0o755)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c")
    return repo


def test_every_template_pins_gitleaks():
    for t in TEMPLATES:
        assert "gitleaks" in tomllib.loads(t.read_text(encoding="utf-8"))["tools"], t.name


@pytest.mark.parametrize("stack", [t.stem for t in TEMPLATES])
def test_every_stack_audit_fails_on_a_leak(repo, stubs, stack):
    assert audit(repo, stubs, stack)[0] == 0
    write(repo, "src/new.txt", LEAK)
    code, out = audit(repo, stubs, stack)
    assert code == 1, out


def test_ignored_dependency_tree_is_not_scanned(repo, stubs):
    write(repo, ".venv/lib/site-packages/fixture.txt", LEAK)
    code, out = audit(repo, stubs)
    assert code == 0, out


def test_untracked_file_is_scanned_and_real_index_untouched(repo, stubs):
    write(repo, "src/new.txt", LEAK)
    code, out = audit(repo, stubs)
    assert code == 1, out
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True)
    assert status.stdout.strip() == "?? src/new.txt"


def test_package_dir_honours_root_gitleaks_toml(repo, stubs):
    write(repo, "pkg/src/fixture.txt", LEAK)
    assert audit(repo / "pkg", stubs)[0] == 1
    write(repo, ".gitleaks.toml", "[extend]\nuseDefault = true\n[allowlist]\npaths = ['''^src/fixture\\.txt$''']\n")
    code, out = audit(repo / "pkg", stubs)
    assert code == 0, out


def test_unprovisioned_cache_fails_as_such_not_as_a_vulnerability(repo, stubs, tmp_path):
    # A cache missing a script foundry-task needs (a failed fetch mise logged only as a
    # warning) must say so, not run the auditor against a missing file.
    cache = tmp_path / "cache"
    cache.mkdir()
    shutil.copy(TASK, cache / "foundry-task")
    env = {**os.environ, "FOUNDRY_STACK": "ts", "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run([shutil.which("sh"), str(cache / "foundry-task"), "audit"], cwd=repo, env=env,
                       capture_output=True, text=True)
    assert r.returncode != 0
    assert "Foundry scripts not provisioned" in r.stderr
    assert "npm-audit-ratchet.mjs" in r.stderr
