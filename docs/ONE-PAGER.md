# DotNetDevMCP - One-Pager

## Problem
AI coding agents using plain `grep` on enterprise `.NET` solutions hallucinate symbol references, miss compiler/DI/EF Core bugs, and run unnecessary full test suites. Frontier model labs also lack containerized, compiler-grounded `.NET 10` Reinforcement Learning (RL) environments with deterministic reward signals.

## Solution
`DotNetDevMCP` gives AI agents Roslyn's exact compiler view over MCP (37 default tools: exact symbol references, safe multi-file refactoring, `dotnet_test_affected` graph execution, `--clean-env` secret isolation) plus `evals/hud-dotnet-bench/`: a stateless, `--network none` `.NET 10` MCP RL evaluation harness with deterministic JSON grading (`reward: 0.0..1.0`), HUD/DataVendor manifest (`hud.json`), and pluggable private unseen enterprise tasksets.

## Verified Proof
- `1,564` NuGet downloads (`v0.3.4` -> `v0.4.0`), `141` clones (`50` unique).
- `5/5` public `.NET 10` showcase RL tasks CI-verified offline under `--network none` (`baseline reward = 0.0` -> `golden reward = 1.0`, `37` MCP tools in isolated non-root container).
- OpenSSF Scorecard supply-chain hardening: `permissions: read-all`, 40-char SHA-pinned GitHub Actions, NuGet `packages.lock.json` pinning, NuGet OIDC Trusted Publishing (`NuGet/login`, zero stored API keys), SLSA `.nupkg` build provenance attestations, and CodeQL C# SAST.

## Enterprise & DataVendor RL Evaluation
- **Public OSS Harness (`MIT`)**: Reproducible `.NET 10` container (`Dockerfile.eval`), deterministic `grade.py`, `hud.json`, and 5 showcase tasks for open benchmarking.
- **Private Commercial Tasksets**: Unseen, zero-PII, gitleaks-clean, anti-contamination-verified `.NET 10` / Roslyn / ASP.NET Core / EF Core task packs (10 to 50+ tasks) ready for RL post-training and enterprise model evaluation.
