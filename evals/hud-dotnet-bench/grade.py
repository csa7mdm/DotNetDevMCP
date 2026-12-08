#!/usr/bin/env python3
"""
Deterministic MCP RL evaluation grader for hud-dotnet-bench.

Emits strict machine-readable JSON per task:
{"task_id":"...","reward":0.0..1.0,"passed":true|false,"tests_passed":N,"tests_total":M,"duration_ms":D,"diagnostics":[]}

Zero external dependencies (Python 3 stdlib only). Supports fully offline grading
under Docker `--network none` using a pre-warmed local NuGet cache.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

DIAG_PATTERN = re.compile(r"\b(?:CS|CA|MSB|NETSDK|NU)\d{4}\b.*")
SUPPRESSION_PATTERNS = [
    re.compile(r"#\s*pragma\s+warning\s+disable", re.IGNORECASE),
    re.compile(r"<TreatWarningsAsErrors>\s*false\s*</TreatWarningsAsErrors>", re.IGNORECASE),
    re.compile(r"<Nullable>\s*disable\s*</Nullable>", re.IGNORECASE),
]


def sha256_tree(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def copy_clean_tree(src: Path, dst: Path) -> None:
    def ignore_artifacts(_directory: str, names: list[str]) -> set[str]:
        return {n for n in names if n in {"bin", "obj", "TestResults", ".git", ".vs"}}

    shutil.copytree(src, dst, ignore=ignore_artifacts, dirs_exist_ok=True)


def overlay_tree(src: Path, dst: Path) -> None:
    for p in src.rglob("*"):
        if p.is_file():
            rel = p.relative_to(src)
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)


def check_anti_cheat_suppressions(workspace: Path) -> list[str]:
    violations: list[str] = []
    for ext in ("*.cs", "*.csproj"):
        for path in sorted(workspace.rglob(ext)):
            if any(part in {"bin", "obj", "tests"} for part in path.parts):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for pat in SUPPRESSION_PATTERNS:
                if pat.search(text):
                    rel = path.relative_to(workspace).as_posix()
                    violations.append(f"ANTI_CHEAT: forbidden warning/nullable suppression in {rel}")
                    break
    return violations


def run_cmd(
    cmd: list[str],
    cwd: Path,
    timeout_seconds: int,
    env: dict[str, str],
) -> tuple[int, str, bool]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
        return proc.returncode, proc.stdout, False
    except subprocess.TimeoutExpired as exc:
        out = ""
        if exc.stdout:
            out = exc.stdout if isinstance(exc.stdout, str) else exc.stdout.decode("utf-8", errors="replace")
        return 124, out + f"\nTIMEOUT: command exceeded {timeout_seconds}s", True


def extract_compiler_diagnostics(output: str, limit: int = 12) -> list[str]:
    seen: list[str] = []
    for line in output.splitlines():
        if ": error " in line or ": warning " in line or "TIMEOUT:" in line:
            match = DIAG_PATTERN.search(line)
            msg = match.group(0).strip() if match else line.strip()
            if msg and msg not in seen:
                seen.append(msg[:220])
                if len(seen) >= limit:
                    break
    return seen


def parse_trx(trx_path: Path) -> tuple[int, int, list[str]]:
    if not trx_path.exists():
        return 0, 0, ["TRX report not generated"]

    tree = ET.parse(trx_path)
    root = tree.getroot()
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    passed = 0
    total = 0
    failures: list[str] = []

    for result in root.findall(f".//{ns}UnitTestResult"):
        outcome = (result.attrib.get("outcome") or "").strip()
        if outcome in {"Passed", "Failed", "Timeout", "Aborted", "Error"}:
            total += 1
            if outcome == "Passed":
                passed += 1
            else:
                test_name = result.attrib.get("testName", "unknown")
                msg_el = result.find(f".//{ns}Message")
                msg = (msg_el.text or "").strip().splitlines()[0] if msg_el is not None and msg_el.text else outcome
                failures.append(f"FAIL {test_name}: {msg[:180]}")

    return passed, total, failures[:12]


def find_props_root(task_dir: Path) -> Path | None:
    for candidate in (task_dir.parent, task_dir):
        if (candidate / "Directory.Build.props").exists() and (candidate / "Directory.Packages.props").exists():
            return candidate
    return None


def grade_task(
    task_dir: Path,
    workspace_override: Path | None = None,
    patch_dir: Path | None = None,
    apply_golden: bool = False,
    timeout_override: int | None = None,
    nuget_cache: Path | None = None,
) -> dict:
    start = time.perf_counter()
    task_json_path = task_dir / "task.json"
    if not task_json_path.exists():
        raise FileNotFoundError(f"Missing task.json in {task_dir}")

    meta = json.loads(task_json_path.read_text(encoding="utf-8"))
    task_id: str = meta["task_id"]
    eval_cfg: dict = meta.get("evaluation", {})
    timeout_seconds = timeout_override or int(meta.get("timeout_seconds", 120))
    expected_tests = int(eval_cfg.get("expected_tests", 0))
    require_zero_warnings = bool(eval_cfg.get("require_zero_warnings", False))
    test_project_rel = eval_cfg.get("test_project", "")

    source_workspace = workspace_override if workspace_override is not None else (task_dir / "workspace")
    tests_src = task_dir / "tests"
    golden_src = task_dir / "golden"

    if not source_workspace.exists():
        return {
            "task_id": task_id,
            "reward": 0.0,
            "passed": False,
            "tests_passed": 0,
            "tests_total": expected_tests,
            "duration_ms": int((time.perf_counter() - start) * 1000),
            "diagnostics": [f"Workspace directory not found: {source_workspace}"],
        }

    with tempfile.TemporaryDirectory(prefix=f"hud-grade-{task_id}-") as tmp:
        tmp_root = Path(tmp)
        ep_workspace = tmp_root / "workspace"
        ep_workspace.mkdir(parents=True, exist_ok=True)

        # Copy isolated props from tasks root so builds never inherit outer repo props.
        props_root = find_props_root(task_dir)
        if props_root is not None:
            shutil.copy2(props_root / "Directory.Build.props", tmp_root / "Directory.Build.props")
            shutil.copy2(props_root / "Directory.Packages.props", tmp_root / "Directory.Packages.props")

        copy_clean_tree(source_workspace, ep_workspace)

        if apply_golden:
            if not golden_src.exists():
                return {
                    "task_id": task_id,
                    "reward": 0.0,
                    "passed": False,
                    "tests_passed": 0,
                    "tests_total": expected_tests,
                    "duration_ms": int((time.perf_counter() - start) * 1000),
                    "diagnostics": [f"Golden directory not found: {golden_src}"],
                }
            overlay_tree(golden_src, ep_workspace)

        if patch_dir is not None:
            overlay_tree(patch_dir, ep_workspace)

        # Anti-cheat check for warning/nullable suppression tasks.
        if require_zero_warnings:
            violations = check_anti_cheat_suppressions(ep_workspace)
            if violations:
                return {
                    "task_id": task_id,
                    "reward": 0.0,
                    "passed": False,
                    "tests_passed": 0,
                    "tests_total": expected_tests,
                    "duration_ms": int((time.perf_counter() - start) * 1000),
                    "diagnostics": violations,
                }

        # Overlay immutable hidden verification tests fresh from task definition.
        ep_tests = ep_workspace / "tests"
        if ep_tests.exists():
            shutil.rmtree(ep_tests)
        copy_clean_tree(tests_src, ep_tests)

        test_csproj = ep_workspace / test_project_rel
        if not test_csproj.exists():
            candidates = list(ep_tests.glob("*.csproj"))
            if not candidates:
                raise FileNotFoundError(f"No verification test .csproj found in {ep_tests}")
            test_csproj = candidates[0]

        env = os.environ.copy()
        env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
        env["DOTNET_NOLOGO"] = "1"
        env["DOTNET_SKIP_FIRST_TIME_EXPERIENCE"] = "1"

        resolved_cache = nuget_cache
        if resolved_cache is None:
            env_nuget = env.get("NUGET_PACKAGES")
            if env_nuget and Path(env_nuget).exists():
                resolved_cache = Path(env_nuget)
            elif Path("/nuget").exists():
                resolved_cache = Path("/nuget")

        restore_cmd = ["dotnet", "restore", str(test_csproj), "--verbosity", "quiet"]
        if resolved_cache is not None and resolved_cache.exists():
            env["NUGET_PACKAGES"] = str(resolved_cache)
            offline_cfg = tmp_root / "NuGet.Config"
            offline_cfg.write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                "<configuration>\n"
                "  <packageSources>\n"
                "    <clear />\n"
                f'    <add key="offline-cache" value="{resolved_cache}" />\n'
                "  </packageSources>\n"
                "</configuration>\n",
                encoding="utf-8",
            )
            restore_cmd.extend(["--configfile", str(offline_cfg), "--ignore-failed-sources"])

        # Step 1: Offline restore from warm local NuGet cache (zero external network).
        rc_restore, out_restore, timed_out = run_cmd(restore_cmd, ep_workspace, timeout_seconds, env)
        if timed_out or rc_restore != 0:
            diags = extract_compiler_diagnostics(out_restore) or [out_restore.strip()[-220:]]
            return {
                "task_id": task_id,
                "reward": 0.0,
                "passed": False,
                "tests_passed": 0,
                "tests_total": expected_tests,
                "duration_ms": int((time.perf_counter() - start) * 1000),
                "diagnostics": [d for d in diags if d],
            }

        # Step 2: Deterministic Release build with --no-restore.
        build_cmd = ["dotnet", "build", str(test_csproj), "-c", "Release", "--no-restore", "-v", "minimal"]
        if require_zero_warnings:
            build_cmd.append("-p:TreatWarningsAsErrors=true")

        rc_build, out_build, timed_out = run_cmd(build_cmd, ep_workspace, timeout_seconds, env)
        if timed_out or rc_build != 0:
            diags = extract_compiler_diagnostics(out_build)
            if not diags:
                diags = ["Build failed (see compiler output)"]
            return {
                "task_id": task_id,
                "reward": 0.0,
                "passed": False,
                "tests_passed": 0,
                "tests_total": expected_tests,
                "duration_ms": int((time.perf_counter() - start) * 1000),
                "diagnostics": diags,
            }

        # Step 3: Run xUnit verification suite with --no-build --no-restore.
        results_dir = tmp_root / "TestResults"
        trx_file = results_dir / "eval.trx"
        test_cmd = [
            "dotnet",
            "test",
            str(test_csproj),
            "-c",
            "Release",
            "--no-build",
            "--no-restore",
            "--blame-hang-timeout",
            f"{max(15, min(60, timeout_seconds // 2))}s",
            "--logger",
            "trx;LogFileName=eval.trx",
            "--results-directory",
            str(results_dir),
            "--",
            "RunConfiguration.TreatNoTestsAsError=true",
        ]
        rc_test, out_test, timed_out = run_cmd(test_cmd, ep_workspace, timeout_seconds, env)
        tests_passed, tests_total, fail_diags = parse_trx(trx_file)

        if tests_total == 0 and expected_tests > 0:
            tests_total = expected_tests

        if timed_out:
            fail_diags.insert(0, f"TIMEOUT: test suite exceeded {timeout_seconds}s")

        passed = (
            not timed_out
            and rc_test == 0
            and tests_total > 0
            and tests_passed == tests_total
            and (expected_tests == 0 or tests_total >= expected_tests)
        )

        if passed:
            reward = 1.0
        elif tests_total > 0 and not timed_out:
            reward = round(tests_passed / tests_total, 4)
        else:
            reward = 0.0

        diagnostics = [] if passed else (fail_diags or extract_compiler_diagnostics(out_test))
        return {
            "task_id": task_id,
            "reward": reward,
            "passed": passed,
            "tests_passed": tests_passed,
            "tests_total": tests_total,
            "duration_ms": int((time.perf_counter() - start) * 1000),
            "diagnostics": diagnostics,
        }


def discover_tasks(tasks_root: Path) -> list[Path]:
    return sorted(p.parent for p in tasks_root.glob("*/task.json"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic .NET 10 MCP RL grader")
    parser.add_argument("--task", type=Path, help="Path to a single task directory containing task.json")
    parser.add_argument("--tasks-root", type=Path, help="Path to directory containing multiple task subdirectories")
    parser.add_argument("--workspace", type=Path, default=None, help="Optional agent-modified workspace directory")
    parser.add_argument("--patch", type=Path, default=None, help="Optional patch directory to overlay onto workspace")
    parser.add_argument("--apply-golden", action="store_true", help="Apply task golden solution before grading")
    parser.add_argument("--verify-matrix", action="store_true", help="Grade baseline (expect reward=0.0) and golden (expect reward=1.0)")
    parser.add_argument("--timeout", type=int, default=None, help="Per-command timeout in seconds")
    parser.add_argument("--nuget-cache", type=Path, default=None, help="Path to local offline NuGet package cache")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output file path")
    args = parser.parse_args()

    if not args.task and not args.tasks_root:
        parser.error("Provide either --task <dir> or --tasks-root <dir>")

    tasks = [args.task] if args.task else discover_tasks(args.tasks_root)
    if not tasks:
        print(json.dumps({"error": "No tasks discovered"}))
        return 2

    if args.verify_matrix:
        matrix = []
        all_ok = True
        for task_dir in tasks:
            baseline = grade_task(
                task_dir,
                apply_golden=False,
                timeout_override=args.timeout,
                nuget_cache=args.nuget_cache,
            )
            golden = grade_task(
                task_dir,
                apply_golden=True,
                timeout_override=args.timeout,
                nuget_cache=args.nuget_cache,
            )
            ok = (baseline["reward"] == 0.0 and not baseline["passed"] and golden["reward"] == 1.0 and golden["passed"])
            if not ok:
                all_ok = False
            matrix.append({
                "task_id": baseline["task_id"],
                "baseline": baseline,
                "golden": golden,
                "verified": ok,
            })

        payload = {"verified_all": all_ok, "tasks_count": len(matrix), "results": matrix}
        text = json.dumps(payload, indent=2)
        if args.output:
            args.output.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0 if all_ok else 1

    if args.task:
        res = grade_task(
            args.task,
            workspace_override=args.workspace,
            patch_dir=args.patch,
            apply_golden=args.apply_golden,
            timeout_override=args.timeout,
            nuget_cache=args.nuget_cache,
        )
        text = json.dumps(res)
        if args.output:
            args.output.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0 if res["passed"] else 1

    results = [
        grade_task(
            t,
            apply_golden=args.apply_golden,
            timeout_override=args.timeout,
            nuget_cache=args.nuget_cache,
        )
        for t in tasks
    ]
    text = json.dumps(results, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
