"""kit-provenance: vendor the generic provenance package (provenance/xp) into a project, and keep it in sync.

    kit-provenance vendor <pkg>/provenance [--with-config] [--prefix MYPROJ] [--project NAME] [--force]
    kit-provenance diff [<pkg>/provenance]        # project copy vs the kit's current copy
    kit-provenance upgrade [<pkg>/provenance] [--force]

The vendored copy is byte-identical to the kit's xp/ plus VENDORED_FROM (kit commit). Project-specific settings live
outside it: provenance.yaml at the repo root and an optional adapter module. A fix made in a project is ported back
to the kit (`diff` shows it), committed there, and then `upgrade`d into every project. `upgrade` refuses when the
project copy has local changes that the kit doesn't have yet (pass --force to drop them).

`vendor` also creates, when absent: provenance.yaml (skeleton), experiments/README.md, the experiment skill
(.claude/skills/experiment/SKILL.md), and with --with-config the config module <pkg>/config.py. It never overwrites
those files; templates are a starting point that each project then edits.
"""
from __future__ import annotations

import argparse
import filecmp
import hashlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
SRC = KIT / "provenance/xp"
CONFIG_SRC = KIT / "provenance/extras/config.py"
TEMPLATES = KIT / "provenance/templates"
STAMP = "VENDORED_FROM"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", STAMP)


def _git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def kit_state() -> tuple[str, bool]:
    """The kit commit and whether provenance/ has uncommitted changes there."""
    return _git(KIT, "rev-parse", "HEAD"), bool(_git(KIT, "status", "--porcelain", "--", "provenance"))


def repo_root(dest: Path) -> Path:
    top = _git(dest if dest.exists() else dest.parent, "rev-parse", "--show-toplevel")
    if not top:
        sys.exit(f"{dest}: not inside a git repo")
    return Path(top)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read_stamp(dest: Path) -> dict:
    """VENDORED_FROM: `key: value` lines, plus `sha256 <hash> <label>` for every file as vendored (in "files")."""
    f = dest / STAMP
    if not f.exists():
        return {}
    out: dict = {"files": {}}
    for line in f.read_text().splitlines():
        if line.startswith("sha256 "):
            _, h, label = line.split(" ", 2)
            out["files"][label] = h
        elif ": " in line and not line.startswith("#"):
            k, v = line.split(": ", 1)
            out[k] = v
    return out


def write_stamp(dest: Path, with_config: bool) -> None:
    commit, dirty = kit_state()
    hashes = "".join(f"sha256 {_sha(p)} {label}\n" for _, p, label in _pairs(dest, with_config) if p and p.exists())
    (dest / STAMP).write_text(f"# Vendored from research-kit/provenance/xp; edit in the kit, then `kit-provenance upgrade`.\n"
                              f"kit_commit: {commit or 'unknown'}\nkit_dirty: {str(dirty).lower()}\n"
                              f"vendored: {time.strftime('%Y-%m-%d')}\nwith_config: {str(with_config).lower()}\n"
                              + hashes)


def find_dest(start: Path) -> Path:
    """The vendored package in the repo containing `start` (the dir holding VENDORED_FROM)."""
    root = repo_root(start)
    hits = [p.parent for p in root.glob("**/provenance/" + STAMP) if ".git" not in p.parts]
    if len(hits) != 1:
        sys.exit(f"give the vendored package dir; found {len(hits)} under {root}: {[str(h) for h in hits]}")
    return hits[0]


def _files(d: Path) -> set[str]:
    return {str(p.relative_to(d)) for p in d.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.name != STAMP and p.suffix != ".pyc"}


def _pairs(dest: Path, with_config: bool) -> list[tuple[Path | None, Path | None, str]]:
    """(kit file, project file, label) for every file of the package (and the config module)."""
    out = []
    for f in sorted(_files(SRC) | _files(dest)):
        k, p = SRC / f, dest / f
        out.append((k if k.exists() else None, p if p.exists() else None, f"{dest.name}/{f}"))
    if with_config:
        out.append((CONFIG_SRC, dest.parent / "config.py", "config.py"))
    return out


def changed(dest: Path, with_config: bool) -> list[str]:
    return [label for k, p, label in _pairs(dest, with_config)
            if k is None or p is None or not p.exists() or not filecmp.cmp(k, p, shallow=False)]


def _fill(text: str, values: dict) -> str:
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", v)
    return text


def vendor(dest: Path, with_config: bool = False, prefix: str | None = None, project: str | None = None,
           force: bool = False, quiet: bool = False) -> Path:
    dest = dest.resolve()
    if dest.name != "provenance":
        sys.exit("vendor into <pkg>/provenance (the config module and docs assume that name)")
    if dest.exists() and not force:
        sys.exit(f"{dest} exists: use `kit-provenance upgrade` (or --force to overwrite)")
    pkg_dir = dest.parent
    pkg_dir.mkdir(parents=True, exist_ok=True)
    if not (pkg_dir / "__init__.py").exists():
        (pkg_dir / "__init__.py").write_text("")
    root = repo_root(pkg_dir)
    pkg = ".".join(pkg_dir.relative_to(root).parts)
    if pkg.startswith("src."):
        pkg = pkg[4:]
    project = project or root.name
    prefix = prefix or "".join(c for c in project.upper() if c.isalnum())[:8] or "XP"
    if with_config and (pkg_dir / "config.py").exists() and not force:
        sys.exit(f"{pkg_dir / 'config.py'} exists (the project's own config module?); keep it and drop --with-config, "
                 "or --force to replace it")
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(SRC, dest, ignore=IGNORE)
    if with_config:
        shutil.copy2(CONFIG_SRC, pkg_dir / "config.py")
    write_stamp(dest, with_config)
    values = {"project": project, "prefix": prefix, "pkg": pkg, "pkg_path": str(dest.relative_to(root)),
              "cli": f"python -m {pkg}.provenance",
              "config_module": f"config_module: {pkg}.config" if with_config else "# config_module: <pkg>.config"}
    made = []
    for tmpl, target in (("provenance.yaml", root / "provenance.yaml"),
                         ("experiments_README.md", root / "experiments/README.md"),
                         ("experiment_SKILL.md", root / ".claude/skills/experiment/SKILL.md")):
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(_fill((TEMPLATES / tmpl).read_text(), values))
            made.append(str(target.relative_to(root)))
    if not quiet:
        print(f"vendored {dest.relative_to(root)} (kit {kit_state()[0][:10]})"
              + (f" and {pkg_dir.relative_to(root)}/config.py" if with_config else ""))
        for m in made:
            print(f"created {m}")
        print(f"next: edit provenance.yaml; optional adapter from {TEMPLATES / 'provenance_adapter.py'};\n"
              f"      gitignore /runs/ and /data (not experiments/runs/); commit; then `python -m {pkg}.provenance ls`")
    return dest


def diff(dest: Path) -> int:
    st = read_stamp(dest)
    with_config = st.get("with_config") == "true"
    head = kit_state()[0]
    print(f"{dest}: vendored from kit {st.get('kit_commit', '?')[:10]} on {st.get('vendored', '?')}; kit is at {head[:10]}")
    n = 0
    for k, p, label in _pairs(dest, with_config):
        if k is None:
            print(f"only in project: {label}")
        elif p is None or not p.exists():
            print(f"only in kit: {label}")
        elif not filecmp.cmp(k, p, shallow=False):
            sys.stdout.flush()
            subprocess.run(["diff", "-u", "--label", f"kit/{label}", "--label", f"project/{label}", str(k), str(p)])
        else:
            continue
        n += 1
    print(f"{n} files differ" if n else "identical to the kit")
    return 1 if n else 0


def local_changes(dest: Path) -> list[str]:
    """Files the project changed (or added or deleted) since they were vendored, by the hashes in VENDORED_FROM."""
    st = read_stamp(dest)
    if not st.get("files"):
        return changed(dest, st.get("with_config") == "true")  # no hashes: any difference from the kit counts
    out = []
    for _, p, label in _pairs(dest, st.get("with_config") == "true"):
        cur = _sha(p) if p is not None and p.exists() else None
        if cur != st["files"].get(label):
            out.append(label)
    return out


def upgrade(dest: Path, force: bool = False) -> None:
    st = read_stamp(dest)
    if not st:
        sys.exit(f"{dest}: no {STAMP}; not a vendored copy")
    local = local_changes(dest)
    if local and not force:
        sys.exit("project copy has changes the kit doesn't have yet (port them to the kit first, or --force):\n  "
                 + "\n  ".join(local))
    with_config = st.get("with_config") == "true"
    todo = changed(dest, with_config)
    shutil.rmtree(dest)
    shutil.copytree(SRC, dest, ignore=IGNORE)
    if with_config:
        shutil.copy2(CONFIG_SRC, dest.parent / "config.py")
    write_stamp(dest, with_config)
    print(f"upgraded {dest} to kit {kit_state()[0][:10]}: " + (", ".join(todo) if todo else "no file changes"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kit-provenance", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("vendor", help="copy the package (and templates) into a project")
    v.add_argument("dest", help="<pkg>/provenance, e.g. mypkg/provenance")
    v.add_argument("--with-config", action="store_true", help="also vendor the YAML config module as <pkg>/config.py")
    v.add_argument("--prefix", help="env var prefix for the provenance.yaml skeleton (default: from the repo name)")
    v.add_argument("--project", help="project name (default: the repo dir name)")
    v.add_argument("--force", action="store_true", help="overwrite an existing copy")
    d = sub.add_parser("diff", help="show how the project's copy differs from the kit")
    d.add_argument("dest", nargs="?")
    u = sub.add_parser("upgrade", help="replace the project's copy with the kit's current one")
    u.add_argument("dest", nargs="?")
    u.add_argument("--force", action="store_true", help="even if the project copy has unported changes")
    a = ap.parse_args(argv)
    if a.cmd == "vendor":
        vendor(Path(a.dest), a.with_config, a.prefix, a.project, a.force)
        return 0
    dest = Path(a.dest).resolve() if a.dest else find_dest(Path.cwd())
    if a.cmd == "diff":
        return diff(dest)
    upgrade(dest, a.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
