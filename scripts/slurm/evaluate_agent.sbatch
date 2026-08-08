#!/bin/bash
# Batch-evaluate the agent against the fixed demo questions.
#
# Each run calls the model several times, so this is a CPU + network job, not a
# GPU one. Results are written to $OPENWATER_DATA_ROOT/outputs so they persist
# on WEKA and can be compared across runs.
#
#   sbatch --export=ALL,OPENWATER_EVAL_REPEATS=5 scripts/slurm/evaluate_agent.sbatch
#SBATCH --job-name=openwater-eval
#SBATCH --output=scripts/slurm/logs/eval-%j.out
#SBATCH --error=scripts/slurm/logs/eval-%j.err
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH --time=02:00:00

set -euo pipefail

: "${OPENWATER_DATA_ROOT:?set OPENWATER_DATA_ROOT to a WEKA path}"
: "${OPENWATER_CONDA_ENV:=openwater-mvp}"
: "${OPENWATER_CONDA_SH:=/mnt/weka/shared-cache/miniforge3/etc/profile.d/conda.sh}"
: "${OPENWATER_EVAL_REPEATS:=3}"

mkdir -p scripts/slurm/logs "${OPENWATER_DATA_ROOT}/outputs"

# shellcheck disable=SC1090
source "${OPENWATER_CONDA_SH}"
conda activate "${OPENWATER_CONDA_ENV}"

echo "job     : ${SLURM_JOB_ID:-interactive}"
echo "repeats : ${OPENWATER_EVAL_REPEATS}"
echo "outputs : ${OPENWATER_DATA_ROOT}/outputs"

python scripts/evaluate_demo_questions.py \
  --repeats "${OPENWATER_EVAL_REPEATS}" \
  --output "${OPENWATER_DATA_ROOT}/outputs/demo-eval-${SLURM_JOB_ID:-local}.json"

echo "done at $(date -Is)"
