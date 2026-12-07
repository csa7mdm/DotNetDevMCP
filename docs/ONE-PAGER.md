# DotNetDevMCP — One-Pager

## Problem
AI coding agents using plain `grep` on enterprise `.NET` solutions hallucinate symbol references and run unnecessary full test suites.

## Solution
`DotNetDevMCP` gives AI agents Roslyn's exact compiler view over MCP: exact references, safe refactoring, `dotnet_test_affected` graph execution, and `--clean-env` secret isolation.

## Verified Proof
- `1,564` NuGet downloads (`v0.3.4`), `141` clones (`50` unique).
- NuGet OIDC Trusted Publishing (`NuGet/login`, zero stored API keys), SLSA `.nupkg` attestations, OpenSSF Scorecard, and CodeQL C# SAST.
