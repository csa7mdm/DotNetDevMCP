"""Official benchmark: build two git refs of the server and drive both over MCP stdio on the same machine.

    python benchmarks/official/bench.py                      # v0.4.1 vs HEAD, 10 rounds
    python benchmarks/official/bench.py --rounds 3 --old v0.4.0 --new main

Needs git, Python 3 and the .NET 10 and 11 SDKs. Writes results.json and summary.md to benchmarks/official/work/.
"""
import argparse, datetime, json, os, platform, statistics, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "polly"))
from mcpc import Mcp  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
POLLY_URL, POLLY_COMMIT = "https://github.com/App-vNext/Polly", "9a81fdc7"
SYMBOL = "Polly.ResiliencePipeline"
TIMED = ["load_s", "find_references_s", "test_affected_s", "peak_mb"]
FIXTURE = {
    "Lib.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>{tfm}</TargetFramework></PropertyGroup></Project>',
    "Pet.cs": "namespace Lib;\npublic record Cat(string Name);\npublic record Dog(string Name);\npublic union Pet(Cat, Dog);\n",
}


def run(*args, cwd=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        sys.exit(f"{' '.join(args)} failed ({r.returncode}):\n{(r.stdout + r.stderr)[-3000:]}")
    return r.stdout.strip()


def verdict(old, new):
    """A difference counts only when the two ranges do not overlap."""
    if max(new) < min(old):
        return "better"
    if min(new) > max(old):
        return "worse"
    return "no clear difference"


def build(ref, work):
    sha = run("git", "rev-parse", "--short", f"{ref}^{{commit}}", cwd=ROOT)
    src, out = os.path.join(work, f"src-{sha}"), os.path.join(work, f"server-{sha}")
    if not os.path.isdir(src):
        run("git", "worktree", "add", "--detach", "--force", src, sha, cwd=ROOT)
    run("dotnet", "publish", "src/DotNetDevMCP.Server", "-c", "Release", "-o", out, cwd=src)
    return {"ref": ref, "commit": sha, "dll": os.path.join(out, "dotnetdevmcp.dll")}


def prepare_polly(work):
    repo = os.path.join(work, "Polly")
    if not os.path.isdir(repo):
        run("git", "clone", "--quiet", POLLY_URL, repo)
    run("git", "checkout", "--quiet", "--detach", POLLY_COMMIT, cwd=repo)
    run("dotnet", "restore", "Polly.slnx", cwd=repo)
    changed = run("git", "ls-files", "*/FaultGenerator.cs", cwd=repo).splitlines()
    return repo, [os.path.join(repo, changed[0])]


def prepare_fixture(work):
    path = os.path.join(work, "fixture-net11")
    os.makedirs(path, exist_ok=True)
    for name, text in FIXTURE.items():
        with open(os.path.join(path, name), "w", encoding="utf-8") as f:
            f.write(text.format(tfm="net11.0") if name.endswith("proj") else text)
    if not os.path.exists(os.path.join(path, "Fixture.sln")):
        run("dotnet", "new", "sln", "--name", "Fixture", "--format", "sln", cwd=path)
        run("dotnet", "sln", "Fixture.sln", "add", "Lib.csproj", cwd=path)
    run("dotnet", "restore", "Fixture.sln", cwd=path)
    return path


def peak_mb(pid):
    """Peak resident memory of the server process. Linux only; MSBuild child processes are not counted."""
    try:
        with open(f"/proc/{pid}/status") as f:
            return next(int(l.split()[1]) // 1024 for l in f if l.startswith("VmHWM:"))
    except (OSError, StopIteration):
        return None


def call(mcp, tool, **kwargs):
    seconds, text = mcp.call(tool, **kwargs)
    ok = not text.startswith(("[isError]", "ERROR:"))
    return seconds, ok, text


def measure(server, repo, changed):
    mcp = Mcp(["dotnet", server["dll"]], cwd=repo)
    try:
        load_s, load_ok, load = call(mcp, "SharpTool_LoadSolution", solutionPath=os.path.join(repo, "Polly.slnx"))
        refs_s, refs_ok, refs = call(mcp, "SharpTool_FindReferences", fullyQualifiedSymbolName=SYMBOL)
        aff_s, aff_ok, aff = call(mcp, "dotnet_test_affected", changedFiles=changed, dryRun=True)
        errors = [t[:300] for ok, t in ((load_ok, load), (refs_ok, refs), (aff_ok, aff)) if not ok]
        selected = sorted(f"{t.get('project')}:{json.dumps(t, sort_keys=True)}" for t in json.loads(aff).get("affectedTests", [])) if aff_ok else []
        return {"load_s": round(load_s, 2), "find_references_s": round(refs_s, 2), "test_affected_s": round(aff_s, 2),
                "peak_mb": peak_mb(mcp.p.pid), "find_references_chars": len(refs), "selected_tests": len(selected),
                "errors": errors}, selected
    finally:
        mcp.close()


def understands_net11(server, fixture):
    mcp = Mcp(["dotnet", server["dll"]], cwd=fixture)
    try:
        _, loaded, _ = call(mcp, "SharpTool_LoadSolution", solutionPath=os.path.join(fixture, "Fixture.sln"))
        _, found, text = call(mcp, "SharpTool_ViewDefinition", fullyQualifiedSymbolName="Lib.Pet")
        return loaded and found and "union Pet" in text
    finally:
        mcp.close()


def summarize(result):
    old, new = result["versions"]
    lines = [f"# {old['ref']} ({old['commit']}) vs {new['ref']} ({new['commit']})", "",
             f"Polly `{POLLY_COMMIT}`, {result['rounds']} rounds after one warm-up, {result['machine']['os']}, "
             f"{result['machine']['cpus']} CPUs, .NET SDK {result['machine']['sdk']}", "",
             "| Measure | Old median (range) | New median (range) | Verdict |", "|---|---|---|---|"]
    for key in TIMED:
        # a failed call returns at once, so a run with errors has no meaningful timing
        a, b = ([r[key] for r in v["runs"] if r[key] is not None and not r["errors"]] for v in (old, new))
        fmt = lambda x: f"{statistics.median(x):g} ({min(x):g} to {max(x):g})" if x else "-"
        if a or b:
            lines.append(f"| {key} | {fmt(a)} | {fmt(b)} | {verdict(a, b) if a and b else 'not comparable'} |")
    lines += ["", "| Check | Old | New |", "|---|---|---|",
              f"| Reads a net11 `union` | {old['net11']} | {new['net11']} |",
              f"| Tool errors | {sum(len(r['errors']) for r in old['runs'])} | {sum(len(r['errors']) for r in new['runs'])} |",
              f"| Tests selected for one file | {old['runs'][0]['selected_tests']} | {new['runs'][0]['selected_tests']} |",
              f"| FindReferences reply, characters | {old['runs'][0]['find_references_chars']} | {new['runs'][0]['find_references_chars']} |",
              "", f"Same tests selected by both versions: {result['same_selection']}",
              "", "Not measured here: whether the selection catches injected faults (see benchmarks/polly)."]
    return "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--old", default="v0.4.1")
    p.add_argument("--new", default="HEAD")
    p.add_argument("--rounds", type=int, default=10)
    p.add_argument("--work", default=os.path.join(HERE, "work"))
    p.add_argument("--selftest", action="store_true")
    a = p.parse_args()
    if a.selftest:
        assert verdict([5, 6], [3, 4]) == "better"
        assert verdict([3, 4], [5, 6]) == "worse"
        assert verdict([3, 5], [4, 6]) == "no clear difference"
        return print("ok")
    if a.rounds < 1:
        p.error("--rounds must be at least 1")
    work = os.path.abspath(a.work)
    os.makedirs(work, exist_ok=True)
    # stop the repo's own MSBuild settings (LangVersion, lock files) leaking into the fixture
    for name in ("Directory.Build.props", "Directory.Build.targets", "Directory.Packages.props"):
        with open(os.path.join(work, name), "w", encoding="utf-8") as f:
            f.write("<Project />\n")

    print("building both versions...", flush=True)
    versions = [build(a.old, work), build(a.new, work)]
    print("preparing Polly and the net11 fixture...", flush=True)
    repo, changed = prepare_polly(work)
    fixture = prepare_fixture(work)

    for v in versions:
        v["net11"] = understands_net11(v, fixture)
        v["runs"], v["selections"] = [], []
    for i in range(a.rounds + 1):  # round 0 warms the disk cache and is dropped
        for v in (versions if i % 2 == 0 else versions[::-1]):  # alternate so drift hits both
            row, selected = measure(v, repo, changed)
            print(f"round {i} {v['ref']}: {row}", flush=True)
            if i:
                v["runs"].append(row)
                v["selections"].append(selected)

    selections = [s for v in versions for s in v.pop("selections")]
    result = {
        "date": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "machine": {"os": platform.platform(), "cpus": os.cpu_count(), "sdk": run("dotnet", "--version", cwd=repo)},
        "polly": POLLY_COMMIT, "rounds": a.rounds, "versions": versions,
        "same_selection": all(s == selections[0] for s in selections),
    }
    for v in versions:
        del v["dll"]
    with open(os.path.join(work, "results.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    summary = summarize(result)
    with open(os.path.join(work, "summary.md"), "w", encoding="utf-8") as f:
        f.write(summary)
    print(summary)
    new = versions[1]
    if not new["net11"] or any(r["errors"] for r in new["runs"]):
        sys.exit("FAIL: the new version has a correctness failure or tool errors (see above)")


if __name__ == "__main__":
    main()
