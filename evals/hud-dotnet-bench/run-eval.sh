#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
IMAGE="${EVAL_IMAGE:-dotnetdevmcp-eval:latest}"
TASKS_DIR="${EVAL_TASKS_DIR:-${SCRIPT_DIR}/tasks}"
SKIP_BUILD="${SKIP_BUILD:-0}"

if [[ "${SKIP_BUILD}" != "1" ]]; then
  echo "[hud-dotnet-bench] Building container image ${IMAGE} ..." >&2
  docker build -f "${SCRIPT_DIR}/Dockerfile.eval" -t "${IMAGE}" "${REPO_ROOT}"
fi

echo "[hud-dotnet-bench] Running offline (--network none) baseline vs golden verification matrix..." >&2
docker run --rm \
  --network none \
  --memory 4g \
  --memory-swap 4g \
  --pids-limit 512 \
  --cap-drop ALL \
  --security-opt no-new-privileges \
  -e EVAL_TASKS_ROOT=/mounted-tasks \
  -v "${TASKS_DIR}:/mounted-tasks:ro" \
  "${IMAGE}" verify-all
