#!/usr/bin/env bash
# Sync checkpoints between the clusters configured in ~/.config/research-kit/env (KIT_CLUSTERS, KIT_HOST_<name>,
# KIT_ROOT_<name>, KIT_HOSTNAME_<name>; see the kit's config/env.example).
# When this script runs on one endpoint and the other endpoint is SSH-reachable, it syncs directly. Otherwise it
# stages through the current host.
#
# Usage: rsync_ckpt.sh [--all] [--dry-run] [--jobs N] [--to <clusters-or-hosts>]... [--base <path>] <ckpt_path>...
#
# A source path must start with <root>/<project> of one cluster; the sub-path is preserved on each destination.
# Give the step directory that directly contains policy/; with any other directory the default filter copies nothing.
# <project> = $CKPT_PROJECT, else the current git repo's directory name.

set -euo pipefail

if (( BASH_VERSINFO[0] * 100 + BASH_VERSINFO[1] < 501 )); then
    echo "Error: this script needs bash 5.1 or newer (this is $BASH_VERSION). Run it from another machine." >&2
    exit 1
fi

KIT_ENV="${RESEARCH_KIT_CONFIG:-$HOME/.config/research-kit}/env"
# shellcheck disable=SC1090
if [[ -f "$KIT_ENV" ]]; then . "$KIT_ENV"; fi
read -ra CLUSTERS <<< "${KIT_CLUSTERS:-}"

PROJECT="${CKPT_PROJECT:-$(basename "$(git rev-parse --show-toplevel 2>/dev/null || pwd)")}"

ALL_FILES=false
DRY_RUN=false
MAX_JOBS="${RSYNC_CKPT_JOBS:-4}"
CKPT_PATHS=()
TO_CLUSTERS=()
CUSTOM_BASE=""

usage() {
    cat >&2 <<EOF
Usage: $(basename "$0") [--all] [--dry-run] [--jobs N] [--to <clusters-or-hosts>]... [--base <path>] <ckpt_path>...

  --all           Include all checkpoint files (default: huggingface + lora_adapter only)
  --dry-run       Show what would be transferred without copying anything
  --jobs N        Maximum number of checkpoint paths to sync in parallel (default: 4)
  --to <dest>     Destination cluster(s) or raw SSH host(s). Repeatable, or
                  comma-separated (e.g. --to alpha,beta or --to my-vm).
                  Defaults to all configured clusters other than the source.
  --base <path>   Base path to use for custom --to hosts. Required when any
                  destination is not in KIT_CLUSTERS.

Configured clusters: ${KIT_CLUSTERS:-none (fill in $KIT_ENV)}

Examples (with KIT_CLUSTERS="alpha beta"):
  # alpha → every other configured cluster
  $(basename "$0") /scratch/me/my-project/runs/foo/global_step_100

  # alpha → beta only, two checkpoints in parallel
  $(basename "$0") --to beta /scratch/me/my-project/runs/foo/global_step_100 /scratch/me/my-project/runs/bar/global_step_100

  # alpha → a host that isn't configured
  $(basename "$0") --to my-vm --base /workspace/my-project /scratch/me/my-project/runs/foo/global_step_100
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --all)     ALL_FILES=true; shift ;;
        --dry-run) DRY_RUN=true;   shift ;;
        --jobs)
            [[ $# -ge 2 ]] || { echo "Error: --jobs requires an argument" >&2; exit 1; }
            MAX_JOBS="$2"
            shift 2
            ;;
        --jobs=*)
            MAX_JOBS="${1#--jobs=}"
            shift
            ;;
        --to)
            [[ $# -ge 2 ]] || { echo "Error: --to requires an argument" >&2; exit 1; }
            IFS=',' read -ra _parts <<< "$2"
            for p in "${_parts[@]}"; do
                p="${p// /}"
                [[ -n "$p" ]] && TO_CLUSTERS+=("$p")
            done
            shift 2
            ;;
        --to=*)
            IFS=',' read -ra _parts <<< "${1#--to=}"
            for p in "${_parts[@]}"; do
                p="${p// /}"
                [[ -n "$p" ]] && TO_CLUSTERS+=("$p")
            done
            shift
            ;;
        --base)
            [[ $# -ge 2 ]] || { echo "Error: --base requires an argument" >&2; exit 1; }
            CUSTOM_BASE="$2"
            shift 2
            ;;
        --base=*)
            CUSTOM_BASE="${1#--base=}"
            shift
            ;;
        -h|--help) usage; exit 0 ;;
        -*) echo "Unknown option: $1" >&2; usage; exit 1 ;;
        *)
            CKPT_PATHS+=("$1")
            shift
            ;;
    esac
done

if [[ ${#CKPT_PATHS[@]} -eq 0 ]]; then
    usage
    exit 1
fi

if ! [[ "$MAX_JOBS" =~ ^[1-9][0-9]*$ ]]; then
    echo "Error: --jobs must be a positive integer" >&2
    exit 1
fi

if [[ ${#CLUSTERS[@]} -eq 0 ]]; then
    echo "Error: KIT_CLUSTERS is empty. Configure your clusters in $KIT_ENV (see the kit's config/env.example)." >&2
    exit 1
fi
for c in "${CLUSTERS[@]}"; do
    h="KIT_HOST_$c"; r="KIT_ROOT_$c"
    if [[ -z "${!h:-}" || -z "${!r:-}" ]]; then
        echo "Error: set $h and $r in $KIT_ENV" >&2
        exit 1
    fi
done

is_configured_cluster() {
    local c
    for c in "${CLUSTERS[@]}"; do [[ "$c" == "$1" ]] && return 0; done
    return 1
}

cluster_base() {
    local r="KIT_ROOT_$1"
    if is_configured_cluster "$1"; then echo "${!r%/}/$PROJECT"; else echo "${CUSTOM_BASE%/}"; fi
}

cluster_host() {
    local h="KIT_HOST_$1"
    if is_configured_cluster "$1"; then echo "${!h}"; else echo "$1"; fi
}

# Print the ssh host of the cluster this machine belongs to (by KIT_HOSTNAME_<name>), or fail.
detect_current_cluster() {
    local c g fqdn
    fqdn="$(hostname -f 2>/dev/null || hostname)"
    for c in "${CLUSTERS[@]}"; do
        g="KIT_HOSTNAME_$c"
        # shellcheck disable=SC2053  # the right side is a glob on purpose
        if [[ -n "${!g:-}" && "$fqdn" == ${!g} ]]; then cluster_host "$c"; return 0; fi
    done
    return 1
}

# Print the cluster whose <root>/<project> contains this path, or fail.
cluster_for_path() {
    local c
    for c in "${CLUSTERS[@]}"; do
        if [[ "$1" == "$(cluster_base "$c")"/* ]]; then echo "$c"; return 0; fi
    done
    return 1
}

ssh_reachable() {
    ssh -o BatchMode=yes -o ConnectTimeout=5 "$1" "exit 0" >/dev/null 2>&1
}

# Drop repeated destinations. With no --to, each checkpoint goes to every configured cluster except its source.
declare -A _seen=()
DEST_CLUSTERS=()
for c in "${TO_CLUSTERS[@]}"; do
    if [[ -z "${_seen[$c]:-}" ]]; then
        _seen[$c]=1
        DEST_CLUSTERS+=("$c")
    fi
done

HAS_CUSTOM_DEST=false
for c in "${DEST_CLUSTERS[@]}"; do
    if ! is_configured_cluster "$c"; then
        HAS_CUSTOM_DEST=true
        break
    fi
done

if $HAS_CUSTOM_DEST && [[ -z "$CUSTOM_BASE" ]]; then
    echo "Error: --base is required when using custom --to hosts" >&2
    exit 1
fi

CURRENT_CLUSTER=""
if CURRENT_CLUSTER=$(detect_current_cluster); then :; else CURRENT_CLUSTER=""; fi

# rsync include/exclude filters for selective sync
if $ALL_FILES; then
    FILTER_ARGS=()
    MODE="all files"
else
    FILTER_ARGS=(
        "--include=policy/"
        "--include=policy/huggingface/"
        "--include=policy/huggingface/**"
        "--include=policy/lora_adapter/"
        "--include=policy/lora_adapter/**"
        "--exclude=*"
    )
    MODE="selective (policy/huggingface + policy/lora_adapter)"
fi

run_direct_sync() {
    local src_host="$1" src_path="$2" dst_host="$3" dst_path="$4"
    if [[ "$CURRENT_CLUSTER" == "$src_host" ]]; then
        echo "--- Direct sync: local ($src_path) → $dst_host:$dst_path ---"
        ssh "$dst_host" "mkdir -p $(printf '%q' "$dst_path")"
        rsync -avz --progress "${FILTER_ARGS[@]}" "$src_path/" "$dst_host:$dst_path/"
    elif [[ "$CURRENT_CLUSTER" == "$dst_host" ]]; then
        echo "--- Direct sync: $src_host:$src_path → local ($dst_path) ---"
        mkdir -p "$dst_path"
        rsync -avz --progress "${FILTER_ARGS[@]}" "$src_host:$src_path/" "$dst_path/"
    else
        echo "Internal error: direct sync requested but current host is neither source nor destination" >&2
        exit 1
    fi
}

run_direct_dry_run() {
    local src_host="$1" src_path="$2" dst_host="$3" dst_path="$4"
    if [[ "$CURRENT_CLUSTER" == "$src_host" ]]; then
        echo "--- Dry-run: local ($src_path) → $dst_host:$dst_path ---"
        rsync -avn "${FILTER_ARGS[@]}" "$src_path/" "$dst_host:$dst_path/"
    elif [[ "$CURRENT_CLUSTER" == "$dst_host" ]]; then
        echo "--- Dry-run: $src_host:$src_path → local ($dst_path) ---"
        rsync -avn "${FILTER_ARGS[@]}" "$src_host:$src_path/" "$dst_path/"
    else
        echo "Internal error: direct dry-run requested but current host is neither source nor destination" >&2
        exit 1
    fi
}

run_staged_sync() {
    local src_host="$1" src_path="$2" dst_host="$3" dst_path="$4"
    local tmp_dir
    tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/ckpt_sync_XXXXXX")
    # shellcheck disable=SC2064  # expand now; runs when this checkpoint's subshell exits, also after a failure
    trap "rm -rf '$tmp_dir'" EXIT
    if [[ "$CURRENT_CLUSTER" == "$src_host" ]]; then
        echo "--- Step 1/2: local ($src_path) → local ($tmp_dir) ---"
        rsync -avz --progress "${FILTER_ARGS[@]}" "$src_path/" "$tmp_dir/"
    else
        echo "--- Step 1/2: $src_host → local ($tmp_dir) ---"
        rsync -avz --progress "${FILTER_ARGS[@]}" "$src_host:$src_path/" "$tmp_dir/"
    fi

    echo ""
    if [[ "$CURRENT_CLUSTER" == "$dst_host" ]]; then
        echo "--- Step 2/2: local ($tmp_dir) → local ($dst_path) ---"
        mkdir -p "$dst_path"
        rsync -avz --progress "$tmp_dir/" "$dst_path/"
    else
        echo "--- Step 2/2: local ($tmp_dir) → $dst_host:$dst_path ---"
        ssh "$dst_host" "mkdir -p $(printf '%q' "$dst_path")"
        rsync -avz --progress "$tmp_dir/" "$dst_host:$dst_path/"
    fi

    echo "Cleaning up $tmp_dir"
    rm -rf "$tmp_dir"
}

run_staged_dry_run() {
    local src_host="$1" src_path="$2" dst_host="$3" dst_path="$4"
    local tmp_dry
    tmp_dry=$(mktemp -d "${TMPDIR:-/tmp}/ckpt_dryrun_XXXXXX")
    # shellcheck disable=SC2064
    trap "rm -rf '$tmp_dry'" EXIT
    if [[ "$CURRENT_CLUSTER" == "$src_host" ]]; then
        echo "--- Dry-run: files that would be copied from local ($src_path) ---"
        rsync -avn "${FILTER_ARGS[@]}" "$src_path/" "$tmp_dry/"
    else
        echo "--- Dry-run: files that would be fetched from $src_host ---"
        rsync -avn "${FILTER_ARGS[@]}" "$src_host:$src_path/" "$tmp_dry/"
    fi
    echo "Destination would be: $dst_host:$dst_path"
    echo "Cleaning up $tmp_dry"
    rm -rf "$tmp_dry"
}

sync_one_ckpt() {
    local CKPT_PATH="$1"
    local SRC_CLUSTER SRC_BASE REL_PATH SRC_HOST SRC_PATH DIRECTION
    local -a DEST_HOSTS DEST_PATHS DESTS
    local c i DST_HOST DST_PATH DIRECT_REASON OTHER_HOST

    if ! SRC_CLUSTER="$(cluster_for_path "$CKPT_PATH")"; then
        echo "Error: $CKPT_PATH is not under any configured cluster's project directory:" >&2
        for c in "${CLUSTERS[@]}"; do echo "  $(cluster_base "$c")  ($c)" >&2; done
        return 1
    fi
    SRC_BASE="$(cluster_base "$SRC_CLUSTER")"

    REL_PATH="${CKPT_PATH#"$SRC_BASE"/}"
    SRC_HOST="$(cluster_host "$SRC_CLUSTER")"
    SRC_PATH="$CKPT_PATH"

    DESTS=("${DEST_CLUSTERS[@]}")
    if [[ ${#DESTS[@]} -eq 0 ]]; then
        for c in "${CLUSTERS[@]}"; do [[ "$c" != "$SRC_CLUSTER" ]] && DESTS+=("$c"); done
    fi
    if [[ ${#DESTS[@]} -eq 0 ]]; then
        echo "Error: no destination: $SRC_CLUSTER is the only configured cluster, so pass --to" >&2
        return 1
    fi
    for c in "${DESTS[@]}"; do
        if [[ "$c" == "$SRC_CLUSTER" ]]; then
            echo "Error: --to cluster '$c' is the source cluster of $CKPT_PATH" >&2
            return 1
        fi
    done

    DEST_HOSTS=()
    DEST_PATHS=()
    for c in "${DESTS[@]}"; do
        DEST_HOSTS+=("$(cluster_host "$c")")
        DEST_PATHS+=("$(cluster_base "$c")/$REL_PATH")
    done

    DIRECTION="$SRC_CLUSTER → $(IFS=,; echo "${DESTS[*]}")"

    echo "=== rsync_ckpt ==="
    echo "Checkpoint: $CKPT_PATH"
    if [[ -n "$CURRENT_CLUSTER" ]]; then
        echo "Current   : $CURRENT_CLUSTER"
    else
        echo "Current   : unknown/non-cluster host"
    fi
    echo "Direction : $DIRECTION"
    echo "Source    : $SRC_HOST:$SRC_PATH"
    for i in "${!DEST_HOSTS[@]}"; do
        echo "Dest      : ${DEST_HOSTS[$i]}:${DEST_PATHS[$i]}"
    done
    echo "Mode      : $MODE"
    $DRY_RUN && echo "*** DRY RUN — no files will be written ***"
    echo ""

    for i in "${!DEST_HOSTS[@]}"; do
        DST_HOST="${DEST_HOSTS[$i]}"
        DST_PATH="${DEST_PATHS[$i]}"

        DIRECT_REASON=""
        if [[ "$CURRENT_CLUSTER" == "$SRC_HOST" || "$CURRENT_CLUSTER" == "$DST_HOST" ]]; then
            OTHER_HOST="$DST_HOST"
            [[ "$CURRENT_CLUSTER" == "$DST_HOST" ]] && OTHER_HOST="$SRC_HOST"
            if ssh_reachable "$OTHER_HOST"; then
                DIRECT_REASON="current host is endpoint and $OTHER_HOST is SSH-reachable"
            fi
        fi

        echo ""
        if [[ -n "$DIRECT_REASON" ]]; then
            echo "Route     : direct ($DIRECT_REASON)"
            if $DRY_RUN; then
                run_direct_dry_run "$SRC_HOST" "$SRC_PATH" "$DST_HOST" "$DST_PATH"
            else
                run_direct_sync "$SRC_HOST" "$SRC_PATH" "$DST_HOST" "$DST_PATH"
            fi
        else
            if [[ "$CURRENT_CLUSTER" == "$SRC_HOST" || "$CURRENT_CLUSTER" == "$DST_HOST" ]]; then
                echo "Route     : staged via current host (other endpoint not SSH-reachable)"
            else
                echo "Route     : staged via current host"
            fi
            if $DRY_RUN; then
                run_staged_dry_run "$SRC_HOST" "$SRC_PATH" "$DST_HOST" "$DST_PATH"
            else
                run_staged_sync "$SRC_HOST" "$SRC_PATH" "$DST_HOST" "$DST_PATH"
            fi
        fi
    done

    echo ""
    echo "=== Done ==="
    for i in "${!DEST_HOSTS[@]}"; do
        if $DRY_RUN; then echo "Dry run: nothing copied to ${DEST_HOSTS[$i]}:${DEST_PATHS[$i]}"
        else echo "Checkpoint synced to ${DEST_HOSTS[$i]}:${DEST_PATHS[$i]}"; fi
    done
}

declare -a LOG_FILES=()
declare -A PID_TO_INDEX=()
failed=false
running=0

cleanup_logs() {
    local log_file
    for log_file in "${LOG_FILES[@]}"; do
        rm -f "$log_file"
    done
}

trap cleanup_logs EXIT

echo "Launching ${#CKPT_PATHS[@]} checkpoint sync(s) with up to $MAX_JOBS in parallel..."

for CKPT_PATH in "${CKPT_PATHS[@]}"; do
    LOG_FILE="$(mktemp "${TMPDIR:-/tmp}/rsync_ckpt_XXXXXX.log")"
    idx=${#LOG_FILES[@]}
    LOG_FILES+=("$LOG_FILE")
    sync_one_ckpt "$CKPT_PATH" >"$LOG_FILE" 2>&1 &
    pid=$!
    PID_TO_INDEX["$pid"]="$idx"
    (( ++running ))

    while (( running >= MAX_JOBS )); do
        if wait -n -p finished_pid; then
            status=0
        else
            status=$?
        fi
        running=$((running - 1))
        idx="${PID_TO_INDEX[$finished_pid]}"
        cat "${LOG_FILES[$idx]}"
        rm -f "${LOG_FILES[$idx]}"
        if (( status != 0 )); then
            failed=true
        fi
    done
done

while (( running > 0 )); do
    if wait -n -p finished_pid; then
        status=0
    else
        status=$?
    fi
    running=$((running - 1))
    idx="${PID_TO_INDEX[$finished_pid]}"
    cat "${LOG_FILES[$idx]}"
    rm -f "${LOG_FILES[$idx]}"
    if (( status != 0 )); then
        failed=true
    fi
done

if $failed; then
    echo "One or more checkpoint syncs failed." >&2
    exit 1
fi

echo "All checkpoint syncs completed."
