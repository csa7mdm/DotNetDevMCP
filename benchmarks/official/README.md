# Official benchmark

Builds two versions of the server from source and drives both over MCP stdio, on one machine, in alternating order.

```sh
python benchmarks/official/bench.py                 # v0.4.1 vs HEAD, 10 rounds after one warm-up
python benchmarks/official/bench.py --rounds 3 --old v0.4.0 --new main
```

Needs git, Python 3 and the .NET 10 and 11 SDKs. Target: [Polly](https://github.com/App-vNext/Polly) pinned at `9a81fdc7`.
Raw runs go to `work/results.json`, the table to `work/summary.md`. CI runs it on every release and on demand
(`.github/workflows/benchmark.yml`).

Rules for quoting a number:

- "better" or "worse" appears only when the two ranges do not overlap.
- A run with a tool error has no timing. A failed call returns at once and would look fast.
- Quote numbers from the CI run, with its machine line. Laptop numbers are indicative only.
- Peak memory is measured on Linux only and excludes MSBuild child processes.

Not covered: whether `dotnet_test_affected` catches injected faults. That is in [../polly](../polly/README.md).
