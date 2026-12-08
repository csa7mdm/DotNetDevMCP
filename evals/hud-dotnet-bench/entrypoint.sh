#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-mcp-stdio}"
shift || true

validate_task_id() {
  local task_id="$1"
  if [[ ! "${task_id}" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$ ]] || [[ "${task_id}" == *".."* ]]; then
    echo "SECURITY: invalid EVAL_TASK_ID '${task_id}'" >&2
    exit 2
  fi
}

prepare_episode_workspace() {
  local task_id="$1"
  validate_task_id "${task_id}"

  local tasks_root="${EVAL_TASKS_ROOT:-/eval/tasks}"
  local task_dir="${tasks_root}/${task_id}"
  if [[ ! -f "${task_dir}/task.json" ]]; then
    echo "Unknown task_id: ${task_id} (checked ${task_dir})" >&2
    exit 2
  fi

  local ep_dir
  ep_dir="$(mktemp -d /tmp/episode-XXXXXX)"
  if [[ -f "${tasks_root}/Directory.Build.props" ]]; then
    cp "${tasks_root}/Directory.Build.props" "${ep_dir}/Directory.Build.props"
  fi
  if [[ -f "${tasks_root}/Directory.Packages.props" ]]; then
    cp "${tasks_root}/Directory.Packages.props" "${ep_dir}/Directory.Packages.props"
  fi
  cp -R "${task_dir}/workspace" "${ep_dir}/workspace"
  chmod -R u+w "${ep_dir}/workspace"

  # Write offline NuGet config pointing strictly to the pre-warmed local cache.
  cat > "${ep_dir}/NuGet.Config" <<'EOF'
<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <packageSources>
    <clear />
    <add key="offline-cache" value="/nuget" />
  </packageSources>
</configuration>
EOF

  echo "${ep_dir}/workspace"
}

case "${MODE}" in
  mcp-stdio)
    EXTRA_ARGS=()
    if [[ -n "${EVAL_TASK_ID:-}" ]]; then
      WS="$(prepare_episode_workspace "${EVAL_TASK_ID}")"
      SLN="$(find "${WS}" -maxdepth 1 -name '*.sln' | head -n 1 || true)"
      if [[ -n "${SLN}" ]]; then
        dotnet restore "${SLN}" --configfile "$(dirname "${WS}")/NuGet.Config" --ignore-failed-sources -v quiet >&2 || true
        EXTRA_ARGS+=(--load-solution "${SLN}")
      fi
      cd "${WS}"
    fi
    exec dotnet /app/dotnetdevmcp.dll "${EXTRA_ARGS[@]}" "$@"
    ;;

  mcp-http)
    PORT="${EVAL_MCP_PORT:-3001}"
    EXTRA_ARGS=(--http --port "${PORT}")
    if [[ -n "${EVAL_TASK_ID:-}" ]]; then
      WS="$(prepare_episode_workspace "${EVAL_TASK_ID}")"
      SLN="$(find "${WS}" -maxdepth 1 -name '*.sln' | head -n 1 || true)"
      if [[ -n "${SLN}" ]]; then
        dotnet restore "${SLN}" --configfile "$(dirname "${WS}")/NuGet.Config" --ignore-failed-sources -v quiet >&2 || true
        EXTRA_ARGS+=(--load-solution "${SLN}")
      fi
      cd "${WS}"
    fi
    exec dotnet /app/dotnetdevmcp.dll "${EXTRA_ARGS[@]}" "$@"
    ;;

  grade)
    TIMEOUT_CAP="${EVAL_TIMEOUT_SECONDS:-300}"
    exec timeout -k 5 "${TIMEOUT_CAP}" python3 /eval/grade.py --nuget-cache /nuget "$@"
    ;;

  verify-all)
    TIMEOUT_CAP="${EVAL_TIMEOUT_SECONDS:-600}"
    TASKS_ROOT="${EVAL_TASKS_ROOT:-/eval/tasks}"
    exec timeout -k 5 "${TIMEOUT_CAP}" python3 /eval/grade.py --tasks-root "${TASKS_ROOT}" --verify-matrix --nuget-cache /nuget "$@"
    ;;

  redteam-test)
    TIMEOUT_CAP="${EVAL_TIMEOUT_SECONDS:-300}"
    TASKS_ROOT="/mounted-tasks"
    if [[ ! -d "${TASKS_ROOT}" ]]; then
      TASKS_ROOT="${EVAL_TASKS_ROOT:-/eval/tasks}"
    fi
    exec timeout -k 5 "${TIMEOUT_CAP}" python3 /eval/test_security_redteam.py --tasks-root "${TASKS_ROOT}" "$@"
    ;;

  *)
    echo "Unsupported entrypoint mode: '${MODE}'. Allowed modes: mcp-stdio, mcp-http, grade, verify-all, redteam-test." >&2
    exit 2
    ;;
esac
