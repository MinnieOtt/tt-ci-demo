#!/usr/bin/env bash
# Append one run's NDJSON to the orphan `ci-data` branch (demo-grade warehouse).
# Swap this script for an S3/BigQuery/Postgres load in production; nothing else changes.
set -euo pipefail
src=$(realpath "$1"); run_id=$2; attempt=${3:-1}
dest="data/runs/${run_id}-${attempt}.ndjson"
wt=$(mktemp -d)/ci-data
trap 'git worktree remove --force "$wt" 2>/dev/null || true' EXIT

git config --global user.name  "ci-data-bot"
git config --global user.email "ci-data-bot@users.noreply.github.com"

if git ls-remote --exit-code --heads origin ci-data >/dev/null 2>&1; then
  git fetch -q origin ci-data
  git worktree add -q --detach "$wt" FETCH_HEAD
else
  git worktree add -q --orphan -b "ci-data-init-$run_id" "$wt"
fi

mkdir -p "$wt/data/runs"
cp "$src" "$wt/$dest"
cd "$wt"
git add "$dest"
git commit -qm "ci-data: run $run_id attempt $attempt"
for i in 1 2 3 4 5; do
  git push -q origin HEAD:refs/heads/ci-data && exit 0
  sleep $((i * 2)); git pull -q --rebase origin ci-data   # another run won the race; replay on top
done
echo "push failed after retries" >&2; exit 1
