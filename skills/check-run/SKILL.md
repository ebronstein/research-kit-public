---
name: check-run
description: Check the status of a training/eval run (slurm + wandb). Given one or more wandb run IDs and/or slurm job IDs (space-separated), reports status, elapsed time, and failure diagnosis. Use when monitoring training jobs or investigating failures.
argument-hint: "<wandb-run-id-or-slurm-job-id> [<wandb-run-id-or-slurm-job-id> ...]"
allowed-tools: Bash, Read, Grep, Glob
---

Check the status of one or more training or eval runs. The arguments are: **$ARGUMENTS**

$ARGUMENTS is a space-separated list of IDs. Each ID is either a **slurm job ID** (all digits, e.g. `1234567`) or a **wandb run ID** (short alphanumeric hash, e.g. `ab12cd34`). Mix and match is fine.

Follow these steps exactly:

## Step 0: Determine Project and Cluster

`PROJECT` is the project's directory name on the clusters: `$CKPT_PROJECT` if set, else the name of the current git repo
(`basename $(git rev-parse --show-toplevel)`).

The clusters are listed in `~/.config/research-kit/env`: each name in `KIT_CLUSTERS` has an ssh host (`KIT_HOST_<name>`)
and a root directory (`KIT_ROOT_<name>`). Unless the project's own CLAUDE.md names other directories:
- `SLURM_LOG_DIR` = `<root>/$PROJECT/slurm/`
- `WANDB_DIR` = `<root>/$PROJECT/wandb/`

If you're on one of the clusters (compare `hostname -f` with `KIT_HOSTNAME_<name>`), run the commands below directly.
Otherwise run them over `ssh <host>`. If you don't know which cluster ran the job, check each one. If no cluster is
configured, ask for the host and directories, and suggest filling in the env file.

## Steps 1–4: Process Each ID

Split `$ARGUMENTS` on whitespace into individual IDs. For **each ID**, run Steps 1–4 below, then present all results together at the end with a clear header per run (e.g. `### Run 1: <id>`).

### Step 1: Resolve IDs

Determine whether the current ID is a **slurm job ID** (all digits) or a **wandb run ID** (short alphanumeric hash).

**If slurm job ID provided:**
- Set `SLURM_JOB_ID=<current-id>`.
- Find the wandb run ID by checking the stderr log for wandb output lines:
  ```
  grep -i "wandb.*run" $SLURM_LOG_DIR/*$SLURM_JOB_ID.err | head -20
  ```
  Look for lines like:
  ```
  wandb: setting up run ab12cd34
  wandb: Run data is saved locally in .../wandb/run-20260101_120000-ab12cd34
  wandb: 🚀 View run at https://wandb.ai/.../runs/ab12cd34
  ```
  Extract the run ID from any of these patterns (the short alphanumeric ID at the end).
- If found, set `WANDB_RUN_ID` and locate the run directory under `$WANDB_DIR/`.

**If wandb run ID provided:**
- Set `WANDB_RUN_ID=<current-id>`.
- Find the run directory: `ls $WANDB_DIR/ | grep $WANDB_RUN_ID`
- Read `$WANDB_DIR/run-*-$WANDB_RUN_ID/files/wandb-metadata.json` and extract the slurm job ID from `slurm.job_id`.
- Set `SLURM_JOB_ID` to that value.

### Step 2: Check Slurm Status

Run:
```
squeue -j $SLURM_JOB_ID -o "%.10i %.9P %.8j %.8u %.2t %.10M %R" 2>&1
```

If the job appears in `squeue`, it is **running** (state `R`), **pending** (state `PD`), or in another active state. Note the elapsed time from the `TIME` column.

If the job is not in `squeue`, check history with:
```
sacct -j $SLURM_JOB_ID --format=JobID,State,Start,End,Elapsed,ExitCode -X 2>&1
```

Determine the final state: RUNNING, PENDING, COMPLETED, FAILED, CANCELLED, TIMEOUT, or UNKNOWN.

### Step 3: Report Status and Duration

Always report:
- **Status**: running / pending / completed / failed / cancelled / timeout
- **Duration**: elapsed time from squeue `TIME` column (if running) or `Elapsed` from sacct (if finished)
- **Wandb run**: run ID and path to wandb run
- **Slurm job**: job ID and path to stderr log
- **Node**: which node(s) the job ran/is running on

### Step 4: Handle Based on Status

#### If RUNNING or PENDING
Just report the status and duration. No log checking needed.

#### If COMPLETED
Check stderr log tail before declaring success — sacct exit codes can be unreliable (e.g., showing 0:0 even when the job script caught a Python/Ray exception and exited non-zero):
- Read the **last 100 lines** of stderr: `tail -n 100 <path-to>.err`
- If a Python traceback, CUDA OOM, or error message is present, treat as **FAILED** and diagnose as described below.
- If no errors, report success and mention where to find results (wandb run directory).

#### If FAILED, CANCELLED, or TIMEOUT

Diagnose the failure:

1. **Check stderr log first** (most informative for errors):
   - Find the log: `ls $SLURM_LOG_DIR/*$SLURM_JOB_ID.err`
   - Read the **last 100 lines** of stderr:
     ```
     tail -n 100 <path-to>.err
     ```
   - Look for: Python tracebacks, CUDA OOM errors, assertion errors, import errors, timeout messages, `slurmstepd: error:` lines.
   - If a larger log window is needed, check the **last 200 lines**.

2. **If stderr is not informative**, check stdout:
   - Read the **last 100 lines** of stdout:
     ```
     tail -n 100 <path-to>.out
     ```
   - Look for training progress, the last logged step, any warning messages.

3. **If more context is needed**, check wandb output.log:
   - `tail -n 50 <wandb-run-dir>/files/output.log`

Provide a **brief summary** of the failure cause (1–3 sentences).

Then offer this follow-up prompt to the user:
> "Would you like me to dig deeper into the logs to understand the root cause and suggest a fix?"

#### If status is UNKNOWN
Report that the job ID couldn't be found in squeue or sacct, and list any slurm log files found for that job ID.
