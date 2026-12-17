"""kit-provenance vendor / diff / upgrade."""
import subprocess
import sys

import pytest

from conftest import KIT_PROV, commit_all, git, kit_provenance, make_project, xp

BIN = KIT_PROV.parent / "bin/kit-provenance"


def kp(cwd, *args, check=True):
    r = subprocess.run([str(BIN), *args], cwd=cwd, capture_output=True, text=True)
    if check and r.returncode:
        raise AssertionError(r.stdout + r.stderr)
    return r


def test_vendor_creates_package_and_templates(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    git(root, "init", "-q")
    r = kp(root, "vendor", "mypkg/provenance", "--with-config", "--prefix", "MP")
    assert "created provenance.yaml" in r.stdout
    assert (root / "mypkg/__init__.py").exists() and (root / "mypkg/config.py").exists()
    assert (root / "mypkg/provenance/VENDORED_FROM").read_text().count("with_config: true") == 1
    assert "env_prefix: MP" in (root / "provenance.yaml").read_text()
    assert "config_module: mypkg.config" in (root / "provenance.yaml").read_text()
    readme = (root / "experiments/README.md").read_text()
    assert "python -m mypkg.provenance" in readme and "$MP_RUN_GROUP" in readme and "{{" not in readme
    skill = (root / ".claude/skills/experiment/SKILL.md").read_text()
    assert skill.startswith("---\nname: experiment") and "{{" not in skill
    # vendored files are byte-identical to the kit
    assert kit_provenance.changed(root / "mypkg/provenance", True) == []
    assert kp(root, "vendor", "mypkg/provenance", check=False).returncode  # exists -> use upgrade
    assert kp(root, "vendor", "other/xp", check=False).returncode  # must be <pkg>/provenance


def test_vendor_keeps_a_projects_own_config_module(tmp_path):
    root = tmp_path / "p"
    (root / "mypkg").mkdir(parents=True)
    git(root, "init", "-q")
    (root / "mypkg/config.py").write_text("# mine\n")
    assert kp(root, "vendor", "mypkg/provenance", "--with-config", check=False).returncode
    kp(root, "vendor", "mypkg/provenance")
    assert (root / "mypkg/config.py").read_text() == "# mine\n"


def test_diff_and_upgrade(tmp_path):
    root = make_project(tmp_path / "p")
    commit_all(root)
    dest = root / "proj/provenance"
    r = kp(root, "diff")  # finds the vendored dir by its stamp
    assert "identical to the kit" in r.stdout
    kp(root, "upgrade")
    # a local fix: diff shows it, upgrade refuses to drop it
    f = dest / "docs.py"
    f.write_text(f.read_text() + "\n# local fix\n")
    r = kp(root, "diff", check=False)
    assert r.returncode == 1 and "+# local fix" in r.stdout
    r = kp(root, "upgrade", check=False)
    assert r.returncode and "provenance/docs.py" in r.stderr
    kp(root, "upgrade", "--force")
    assert "local fix" not in f.read_text()
    assert "identical" in kp(root, "diff").stdout
    # the upgraded copy still works
    commit_all(root)
    xp(root, "run", "--name", "t", "--purpose", "p", "--", "true")


def test_upgrade_brings_kit_changes_when_no_local_ones(tmp_path, monkeypatch):
    """Simulate a kit change: point the kit source at a modified copy of xp/."""
    import shutil
    root = make_project(tmp_path / "p")
    kit_copy = tmp_path / "kit_xp"
    shutil.copytree(kit_provenance.SRC, kit_copy, ignore=kit_provenance.IGNORE)
    (kit_copy / "docs.py").write_text((kit_copy / "docs.py").read_text() + "\n# kit fix\n")
    monkeypatch.setattr(kit_provenance, "SRC", kit_copy)
    dest = root / "proj/provenance"
    assert kit_provenance.changed(dest, True) == ["provenance/docs.py"]
    kit_provenance.upgrade(dest)
    assert "# kit fix" in (dest / "docs.py").read_text()
