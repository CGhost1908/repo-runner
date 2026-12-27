#!/usr/bin/env bash
# usage: tools/batch_trials.sh PREFIX BASEPORT owner/repo...   (runs trials in parallel, logs in .trials/)
cd "$(dirname "$0")/.."
T=.trials; mkdir -p $T
pre=$1; base=$2; shift 2; i=0
for r in "$@"; do i=$((i+1)); timeout 900 uv run python tools/repo_trial.py https://github.com/$r --port $((base+i)) --tail 100000 > $T/${pre}_$i.log 2>&1 & done
wait
for f in $T/${pre}_*.log; do echo "== $f"; grep -E "VERDICT|^DETECT|\[ENV\]" $f; done
