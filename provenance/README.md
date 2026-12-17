# provenance: experiment provenance for every project (`xp`)

Generic engine plus per-project config, like `kit-storage`. One difference: the code is **vendored** into each
project, because clusters often can't reach the kit, and each run records the project commit, so the
provenance code that ran should be part of that commit.

What it does: `xp run` records each command as a run (commit on a clean tree, command, resolved config, inputs with
hashes and lineage, outputs, artifacts, venv, host, slurm attempts, heartbeat), with the manifest committed under
`experiments/runs/`. It handles slurm requeue and preemption (attempts of one run), `xp pull` brings cluster runs to
your machine, and `xp check` lints that every takeaway in the campaign/experiment docs cites runs that exist, are ok
and unchanged. Plus named datasets (`xp release`), external imports (`xp import`), and `wandb_init`. The user-facing
rules are in the experiments README template (`templates/experiments_README.md`).

## Layout

```
provenance/
  xp/                     # the package, vendored as <pkg>/provenance/ (byte-identical, plus VENDORED_FROM)
    settings.py           #   reads provenance.yaml and the adapter: every project-specific setting is here
    templates/            #   campaign/experiment/log doc templates used by `xp new`
    _site/, xp_run.sh     #   argparse capture hook; several runs per sbatch job
  extras/config.py        # optional YAML config loader (--config/--set/include:/run:), vendored as <pkg>/config.py
  templates/              # copied once by `vendor`, then the project's own: provenance.yaml, experiments/README.md,
                          #   the `experiment` skill, an adapter skeleton
  kit_provenance.py       # bin/kit-provenance
  tests/
```

## Adopting it in a project

```bash
cd ~/<project>
kit-provenance vendor <pkg>/provenance --with-config --prefix XP   # --with-config: also <pkg>/config.py
$EDITOR provenance.yaml                      # wandb project, default_task, clusters, adapter
cp ~/research-kit/provenance/templates/provenance_adapter.py <pkg>/   # optional: run-group rules etc.
printf '/data\n/runs/\n' >> .gitignore      # run dirs and the index; NOT experiments/runs/ (manifests are committed)
git add -A && git commit -m "Vendor provenance from research-kit"
python -m <pkg>.provenance ls
```

`vendor` creates `provenance.yaml`, `experiments/README.md` and `.claude/skills/experiment/SKILL.md` only when they
are absent, and refuses to replace an existing `<pkg>/config.py`. Append project notes to the README's last section.
Needs `pyyaml` in the project venv (and on the cluster).

## provenance.yaml

At the repo root (or `$XP_CONFIG`). All keys are optional; the defaults give the layout below.

| Key | Default | Used for |
|---|---|---|
| `project` | repo dir name | default for `wandb_project` |
| `env_prefix` | `XP` | `<P>_RUN_DIR`, `_RUN_ID`, `_RUN_NAME`, `_RUN_PURPOSE`, `_RUN_ATTEMPT`, `_RUN_GROUP`, `_RUN_TAGS`, `_CMD_PYTHON`, `_RUNS_ROOT`, `_GROUP_MAP`, `_CAPTURE_ARGS` |
| `wandb_project` | `project` | `provenance.wandb_init` ($WANDB_PROJECT wins) |
| `default_task` | none | `xp import` group `<task>/imports`, help examples |
| `paths.data` / `runs` / `runs_root` / `releases` / `experiments` / `configs` | `data`, `data/runs`, `runs`, `data`, `experiments`, `configs` | work root = resolved parent of `data`; `runs_root` and `releases` are under the work root |
| `doc_prefixes` | `[experiments/, .claude/]` | changes there (or to `*.md`) don't make a run dirty |
| `external_dir` | off | record the commit of each git checkout in it |
| `cluster_env` | `[<P>_CLUSTER]` | env vars naming the cluster (`env.cluster`) |
| `clusters` | none | `xp pull <name>`: `{host, runs: [<checkout>/data/runs, ...]}`, globs allowed |
| `config_module` | none | module with `config_args(tokens)` and `run_meta(cmd)`, e.g. `<pkg>.config` |
| `adapter` | none | module with any of the hooks below |

## Adapter hooks

| Hook | Default | Use it for |
|---|---|---|
| `suggest_group(name, command) -> str \| None` | None, so `misc` | naming run groups from the command |
| `perm_path(path) -> str` | identity | recording the permanent path of a file that sits on expiring storage |
| `config_args(tokens) -> (paths, sets)` | `config_module`'s, else `--config`/`--set` tokens | your own config flags |
| `run_meta(cmd) -> dict` | `config_module`'s, else the `run:` section of the `--config` files (no includes) | your own config format |

## Keeping copies in sync

```bash
kit-provenance diff        # in a project: its copy vs the kit's (finds <pkg>/provenance by VENDORED_FROM)
kit-provenance upgrade     # replace it with the kit's; refuses if the project changed files since vendoring
```

Fix bugs in the kit, commit, then `upgrade` each project (and commit there). A fix made in a project first: `diff`
shows it; port it to the kit, then `upgrade --force` there. `VENDORED_FROM` records the kit commit and the hash of
every vendored file, which is how `upgrade` tells local edits from kit changes. The project templates
(experiments README, skill) are not upgraded: they are the project's to edit.

## Tests

```bash
cd ~/research-kit/provenance && python -m pytest tests    # any venv with pytest + pyyaml
```

## Known issues

- `xp check` fails with `IsADirectoryError` when a recorded `--out` is a directory. Record the files in it instead.
- A progress bar that only writes `\r` (tqdm's default) doesn't show up in the log through `xp run` until it prints a
  newline. Log progress as lines as well.
