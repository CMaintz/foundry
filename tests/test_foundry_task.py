"""How the mise templates hand their task bodies to scripts/foundry-task.

A consumer's mise.toml keeps one line per task; the body runs from the cached script. A
line naming a task the script does not have, a task that runs the script before
setup:foundry-scripts has verified it, or a template that never fetches the script, each
breaks or bypasses the gate in every repo scaffolded from that template.
"""

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TASK = ROOT / "scripts" / "foundry-task"
TEMPLATES = sorted((ROOT / "mise").glob("*.toml"))
SH = shutil.which("sh") or "sh"
CALL = re.compile(r'^"\$HOME/\.local/opt/foundry-scripts-\$FOUNDRY_SCRIPTS_REF/foundry-task" (\S+)$')


def load(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


def foundry_task(stack, *args):
    env = {**os.environ, "FOUNDRY_STACK": stack}
    return subprocess.run([SH, str(TASK), *args], env=env, capture_output=True, text=True)


def delegated(template):
    """{task name: the foundry-task argument} for every task whose run calls the script."""
    out = {}
    for name, spec in load(template)["tasks"].items():
        if name == "setup:foundry-scripts":  # fetches the script, by name in its digest list
            continue
        run = spec.get("run", "")
        for cmd in run if isinstance(run, list) else [run]:
            m = CALL.match(cmd)
            if m:
                out[name] = m[1]
            else:
                assert "foundry-task" not in cmd, f"{template.name} [{name}] calls foundry-task off the cache path: {cmd}"
    return out


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.stem)
def test_template_names_its_own_stack(template):
    assert load(template)["env"]["FOUNDRY_STACK"] == template.stem


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.stem)
def test_every_delegated_task_exists_in_the_script(template):
    calls = delegated(template)
    assert {"fix", "lint", "typecheck", "test", "audit"} <= calls.keys(), calls
    listed = foundry_task(template.stem, "--list").stdout.split()
    for name, arg in calls.items():
        assert arg == name, f"{template.name} [{name}] runs foundry-task {arg}"
        assert arg in listed, f"{template.name} [{name}]: foundry-task has no {arg} for {template.stem}"


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.stem)
def test_every_delegated_task_verifies_the_script_first(template):
    tasks = load(template)["tasks"]
    for name in delegated(template):
        assert "setup:foundry-scripts" in tasks[name].get("depends", []), f"{template.name} [{name}]"


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.stem)
def test_template_fetches_the_script(template):
    body = load(template)["tasks"]["setup:foundry-scripts"]["run"]
    assert re.search(r"^foundry-task [0-9a-f]{64}$", body, re.M), template.name


def test_unknown_task_fails_instead_of_passing():
    r = foundry_task("ts", "lnit")
    assert r.returncode == 2
    assert "no task 'lnit'" in r.stderr

