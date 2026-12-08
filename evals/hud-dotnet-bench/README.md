# hud-dotnet-bench (DotNetDevMCP RL Evaluation Harness)

Stateless, containerized `.NET 10` MCP RL evaluation environment built on top of `DotNetDevMCP.Server`.

## Design

- **Containerized Runtime (`Dockerfile.eval`)**: Built from the same SHA-pinned `mcr.microsoft.com/dotnet/sdk:10.0` digest as the root `Dockerfile`, running as non-root user `mcp` (uid 10001) with setuid/setgid bits stripped, `--network none`, `--cap-drop ALL`, `--security-opt no-new-privileges`, and a pre-warmed offline NuGet cache at `/nuget`.
- **MCP Transport**: Exposes all 37 default `DotNetDevMCP` Roslyn, build, test, analysis, and orchestration tools over `stdio` (`mcp-stdio`) or localhost `streamable-http` (`mcp-http`), mounting a fresh isolated workspace copy per episode under `/tmp/episode-*`.
- **Deterministic Grader (`grade.py`)**: Zero-dependency Python 3 grader that overlays immutable hidden verification tests onto the episode workspace, runs offline `dotnet restore` + `dotnet build --no-restore` + `dotnet test --no-build --no-restore`, parses TRX output, and emits machine-readable JSON:

```json
{
  "task_id": "task-01-roslyn-refactor",
  "reward": 1.0,
  "passed": true,
  "tests_passed": 3,
  "tests_total": 3,
  "duration_ms": 4120,
  "diagnostics": []
}
```

## Public Showcase Tasks (5)

| Task ID | Domain | Difficulty | Failure Mode |
|---|---|---|---|
| `task-01-roslyn-refactor` | Roslyn refactoring | Medium | Multi-project symbol rename + signature change across explicit interface & callers |
| `task-02-async-deadlock-cancellation` | Async concurrency | Medium | Sync-over-async deadlock under single-threaded `SynchronizationContext` + dropped `CancellationToken` |
| `task-03-efcore-nplus1-concurrency` | EF Core + SQLite | Hard | N+1 SQL query explosion, missing `AsNoTracking()`, and optimistic concurrency tracking conflict |
| `task-04-nullable-generics` | Compiler / Types | Medium | Invalid generic variance (`CS1961`), `class` constraint blocking value types, and NRT warnings-as-errors |
| `task-05-minimal-api-di-lifetime` | ASP.NET Core DI | Medium | Captive `Scoped` dependency injected into `Singleton` causing `ValidateScopes` failure & tenant bleed |

## Quick Start

Verify all 5 showcase tasks offline (`--network none`), asserting baseline `reward = 0.0` and golden `reward = 1.0`:

```powershell
# Windows (PowerShell)
./evals/hud-dotnet-bench/run-eval.ps1
```

```bash
# Linux / macOS
./evals/hud-dotnet-bench/run-eval.sh
```

Launch an isolated MCP episode for a specific task:

```bash
docker run -i --rm --network none \
  --memory 4g --memory-swap 4g --pids-limit 512 \
  --cap-drop ALL --security-opt no-new-privileges \
  -e EVAL_TASK_ID=task-01-roslyn-refactor \
  dotnetdevmcp-eval:latest mcp-stdio
```

## Enterprise & DataVendor Tasksets

This open-source harness and its 5 public showcase tasks define the exact container, MCP, and reward contract. Private unseen `.NET 10` enterprise RL tasksets (10 to 50+ tasks with anti-contamination certification and zero-PII guarantees) plug directly into this harness via `-v <private-tasks-dir>:/mounted-tasks:ro`.
