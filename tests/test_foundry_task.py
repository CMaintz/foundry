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



def test_smells_runs_foundry_smells_on_the_venv_python(tmp_path):
    # foundry-smells is a python3-shebang script; on Windows `python3` can be the Store stub,
    # so smells must hand it to the habit-hooks venv's own interpreter, not the shebang.
    venv = tmp_path / "home" / ".local" / "opt" / "habit-hooks-typescript-1.5.0" / "bin"
    venv.mkdir(parents=True)
    calls = tmp_path / "python-calls"
    (venv / "habit-hooks").write_text("#!/bin/sh\necho habit-hooks 1.5.0\n", encoding="utf-8")
    (venv / "python").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{calls.as_posix()}"\n', encoding="utf-8")
    for f in venv.iterdir():
        f.chmod(0o755)
    repo = tmp_path / "repo"
    (repo / ".habit-hooks").mkdir(parents=True)
    (repo / ".habit-hooks" / "config.toml").write_text("", encoding="utf-8")
    (repo / ".habit-hooks" / "snooze.json").write_text("{}", encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-qm", "c"], cwd=repo, check=True)
    env = {**os.environ, "FOUNDRY_STACK": "ts", "HOME": str(tmp_path / "home"), "FOUNDRY_BASE_REF": "HEAD",
           "HABIT_HOOKS_PLUGIN": "habit-hooks-typescript", "HABIT_HOOKS_VERSION": "1.5.0"}
    r = subprocess.run([SH, str(TASK), "smells"], cwd=repo, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    args = calls.read_text(encoding="utf-8").splitlines()
    assert Path(args[0]).name == "foundry-smells"
    assert args[2:] == ["--branch", subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True,
                                                   text=True).stdout.strip()]


def pmd_setup(tmp_path, curl_body, **env):
    """Run java setup:pmd with a stub curl; returns (result, install dir)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "curl").write_text("#!/bin/sh\n" + curl_body, encoding="utf-8")
    (bin_dir / "curl").chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    run_env = {**os.environ, "FOUNDRY_STACK": "java", "HOME": str(home), "PMD_VERSION": "7.27.0",
               "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", **env}
    r = subprocess.run([SH, str(TASK), "setup:pmd"], env=run_env, capture_output=True, text=True)
    return r, home / ".local" / "opt" / "pmd-bin-7.27.0"


def test_setup_pmd_fails_when_the_download_fails(tmp_path):
    # Otherwise the gate's no-var and Java smell checks later run with no PMD at all.
    r, dst = pmd_setup(tmp_path, "exit 22\n")
    assert r.returncode != 0
    assert not dst.exists()


def fake_pmd_zip(tmp_path):
    import hashlib
    import zipfile
    z = tmp_path / "pmd.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("pmd-bin-7.27.0/bin/pmd", "#!/bin/sh\n")
    return z, hashlib.sha256(z.read_bytes()).hexdigest()


SERVE = 'while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done\ncp "{}" "$out"\n'


def test_setup_pmd_installs_a_download_matching_its_digest(tmp_path):
    z, sha = fake_pmd_zip(tmp_path)
    r, dst = pmd_setup(tmp_path, SERVE.format(z.as_posix()), PMD_SHA256=sha)
    assert r.returncode == 0, r.stderr
    assert (dst / "bin" / "pmd").exists()


def test_setup_pmd_refuses_a_download_not_matching_its_digest(tmp_path):
    # A swapped release asset or a proxy page must not land on PATH as PMD.
    z, _ = fake_pmd_zip(tmp_path)
    r, dst = pmd_setup(tmp_path, SERVE.format(z.as_posix()))
    assert r.returncode != 0
    assert "sha256" in r.stderr
    assert not dst.exists()


def test_setup_pmd_refuses_a_version_with_no_known_digest(tmp_path):
    z, _ = fake_pmd_zip(tmp_path)
    r, _ = pmd_setup(tmp_path, SERVE.format(z.as_posix()), PMD_VERSION="7.0.0")
    assert r.returncode != 0
    assert "PMD_SHA256" in r.stderr


def test_list_for_an_unknown_stack_fails():
    r = foundry_task("cobol", "--list")
    assert r.returncode == 2
    assert "unknown stack" in r.stderr


def test_every_listed_task_runs_functions_that_exist():
    # A table entry naming a misspelt or deleted function lists fine and then fails only when
    # a repo runs that task.
    text = TASK.read_text(encoding="utf-8")
    defined = set(re.findall(r"^([a-z_]+)\(\) \{", text, re.M))
    table = re.search(r"^task_table\(\) \{\n  cat <<'EOF'\n(.*?)\nEOF\n\}", text, re.M | re.S)
    assert table, "foundry-task has no task_table"
    rows = [line.split() for line in table.group(1).splitlines() if line.strip()]
    assert rows
    for key, *fns in rows:
        assert fns, key
        for fn in fns:
            assert fn in defined, f"{key} runs undefined {fn}"
