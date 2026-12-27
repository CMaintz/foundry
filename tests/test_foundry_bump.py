"""scripts/foundry-bump: moves a consumer's FOUNDRY_SCRIPTS_REF to Foundry's newest release
tag and copies that tag's sha256 lines, or changes nothing when the repo is current.

Foundry is played by a local git repo (FOUNDRY_URL), so no test touches the network. A
wrong rewrite fails every fetch in the repo it lands in, or leaves a digest the tag never
had; a missed "current" check opens a bump PR every day.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BUMP = ROOT / "scripts" / "foundry-bump"
TEMPLATE = (ROOT / "mise" / "ts.toml").read_text(encoding="utf-8")


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout


DIGEST = re.compile(r"[\w./-]+ [0-9a-f]{64}")
OLD = {"foundry-task": "a" * 64, "foundry-verb-wrap": "b" * 64}
NEW = {"foundry-task": "c" * 64, "foundry-verb-wrap": "b" * 64, "foundry-smells": "d" * 64}


def pinned(ref, digests):
    """The ts template pinned to `ref`, with `digests` as its sha256 lines."""
    lines = TEMPLATE.split("\n")
    idx = [i for i, ln in enumerate(lines) if DIGEST.fullmatch(ln)]
    lines[idx[0] : idx[-1] + 1] = [f"{n} {d}" for n, d in digests.items()]
    return re.sub(r'^FOUNDRY_SCRIPTS_REF = "[^"]*"$', f'FOUNDRY_SCRIPTS_REF = "{ref}"', "\n".join(lines), flags=re.M)


@pytest.fixture
def foundry(tmp_path):
    """A local stand-in for Foundry: tags v2.14.0 and v2.15.0, a v2 alias, and a branch
    named like a newer release that must not count."""
    repo = tmp_path / "foundry"
    (repo / "mise").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    for tag, digests in (("v2.14.0", OLD), ("v2.15.0", NEW)):
        (repo / "mise" / "ts.toml").write_text(pinned(tag, digests), encoding="utf-8", newline="\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", tag)
        git(repo, "tag", tag)
    git(repo, "tag", "v2")
    git(repo, "branch", "v9.0.0")
    return repo


def run(consumer, foundry):
    env = {**os.environ, "FOUNDRY_URL": str(foundry)}
    return subprocess.run([sys.executable, str(BUMP), str(consumer)], env=env, capture_output=True, text=True)


def test_bumps_ref_and_copies_the_new_tags_digests(tmp_path, foundry):
    consumer = tmp_path / "mise.toml"
    consumer.write_text(pinned("v2.14.0", OLD), encoding="utf-8", newline="\n")
    r = run(consumer, foundry)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "v2.15.0"
    assert consumer.read_text(encoding="utf-8") == pinned("v2.15.0", NEW)


def test_keeps_the_repos_own_edits(tmp_path, foundry):
    consumer = tmp_path / "mise.toml"
    custom = pinned("v2.14.0", OLD).replace('node = "22.14.0"', 'node = "22.23.4"')
    consumer.write_text(custom, encoding="utf-8", newline="\n")
    assert run(consumer, foundry).returncode == 0
    assert consumer.read_text(encoding="utf-8") == pinned("v2.15.0", NEW).replace('node = "22.14.0"', 'node = "22.23.4"')


def test_current_repo_is_left_alone(tmp_path, foundry):
    consumer = tmp_path / "mise.toml"
    consumer.write_text(pinned("v2.15.0", NEW), encoding="utf-8", newline="\n")
    r = run(consumer, foundry)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ""
    assert consumer.read_text(encoding="utf-8") == pinned("v2.15.0", NEW)


def test_repo_without_a_stack_is_refused(tmp_path, foundry):
    consumer = tmp_path / "mise.toml"
    old_layout = pinned("v2.14.0", OLD).replace('FOUNDRY_STACK = "ts"\n', "")
    consumer.write_text(old_layout, encoding="utf-8", newline="\n")
    r = run(consumer, foundry)
    assert r.returncode == 2
    assert "FOUNDRY_STACK" in r.stderr
    assert consumer.read_text(encoding="utf-8") == old_layout


def test_unreachable_foundry_changes_nothing(tmp_path):
    consumer = tmp_path / "mise.toml"
    consumer.write_text(pinned("v2.14.0", OLD), encoding="utf-8", newline="\n")
    r = run(consumer, tmp_path / "no-such-repo")
    assert r.returncode == 2
    assert consumer.read_text(encoding="utf-8") == pinned("v2.14.0", OLD)


@pytest.mark.parametrize("ref", ["0123456789abcdef0123456789abcdef01234567", "v2", "main"])
def test_a_pin_that_is_not_a_release_is_left_alone(tmp_path, foundry, ref):
    # A SHA or branch pin may be ahead of the newest tag; moving it would go backwards.
    consumer = tmp_path / "mise.toml"
    consumer.write_text(pinned(ref, OLD), encoding="utf-8", newline="\n")
    r = run(consumer, foundry)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ""
    assert "not a Foundry release" in r.stderr
    assert consumer.read_text(encoding="utf-8") == pinned(ref, OLD)


def test_newest_release_is_picked_by_number_not_text(tmp_path):
    repo = tmp_path / "foundry"
    (repo / "mise").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    for tag, digests in (("v2.10.0", NEW), ("v2.9.0", OLD)):
        (repo / "mise" / "ts.toml").write_text(pinned(tag, digests), encoding="utf-8", newline="\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", tag)
        git(repo, "tag", tag)
    consumer = tmp_path / "mise.toml"
    consumer.write_text(pinned("v2.9.0", OLD), encoding="utf-8", newline="\n")
    r = run(consumer, repo)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "v2.10.0"
    assert consumer.read_text(encoding="utf-8") == pinned("v2.10.0", NEW)
