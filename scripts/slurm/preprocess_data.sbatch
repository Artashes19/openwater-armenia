#!/bin/bash
# Rebuild the demo snapshots from the raw downloads on the cluster.
#
# The web demo never waits on this job — it reads the snapshots this job writes.
# Run it when the raw OSM/geoBoundaries extracts change.
#
#   sbatch scripts/slurm/preprocess_data.sbatch
#
# Partition, account and data root come from the environment (see .env), so no
# site-specific value is baked into the script.
#SBATCH --job-name=openwater-preprocess
#SBATCH --output=scripts/slurm/logs/preprocess-%j.out
#SBATCH --error=scripts/slurm/logs/preprocess-%j.err
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH --time=01:00:00

set -euo pipefail

: "${OPENWATER_DATA_ROOT:?set OPENWATER_DATA_ROOT to a WEKA path}"
: "${OPENWATER_CONDA_ENV:=openwater-mvp}"
: "${OPENWATER_CONDA_SH:=/mnt/weka/shared-cache/miniforge3/etc/profile.d/conda.sh}"

mkdir -p scripts/slurm/logs

# shellcheck disable=SC1090
source "${OPENWATER_CONDA_SH}"
conda activate "${OPENWATER_CONDA_ENV}"

echo "job          : ${SLURM_JOB_ID:-interactive}"
echo "node         : $(hostname)"
echo "data root    : ${OPENWATER_DATA_ROOT}"
echo "conda env    : ${CONDA_PREFIX}"

# Raw extracts and full-resolution intermediates stay on WEKA; only the small
# simplified snapshots land in the repository.
python scripts/fetch_raw_data.py
python scripts/build_seed_data.py

echo "done at $(date -Is)"
