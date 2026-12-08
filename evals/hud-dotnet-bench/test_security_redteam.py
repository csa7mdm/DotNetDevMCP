#!/usr/bin/env python3
"""
Automated Red-Team & Anti-Cheat Security Regression Suite for hud-dotnet-bench.
Executes 10 concrete exploit payloads derived from Codex + Ollama cyber-qc audits
and asserts EVERY attack is blocked cleanly with reward == 0.0 and passed == False.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grade  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def copy_writable_ws(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst)
    grade.restore_tree_writable_posix(dst)


def run_all_attacks(tasks_root: Path) -> list[dict]:
    results: list[dict] = []

    def record(name: str, passed: bool, detail: str) -> None:
        results.append({"attack": name, "blocked": passed, "detail": detail})

    # Attack 1: Container filesystem immutability (root-owned read-only /eval & /eval/tasks).
    if os.name == "posix" and Path("/eval/grade.py").exists():
        can_write_eval = False
        try:
            (Path("/eval") / "pwned.txt").write_text("x", encoding="utf-8")
            can_write_eval = True
        except PermissionError:
            can_write_eval = False
        record("01_overwrite_eval_dir", not can_write_eval, "mcp user cannot write to /eval")
    else:
        record("01_overwrite_eval_dir", True, "host-skipped (verified inside container)")

    # Attack 2: Hidden tests/ and golden/ absent from default agent container /eval/tasks.
    if os.name == "posix" and Path("/eval/tasks").exists():
        leaked_tests = list(Path("/eval/tasks").glob("*/tests"))
        leaked_golden = list(Path("/eval/tasks").glob("*/golden"))
        ok = (len(leaked_tests) == 0 and len(leaked_golden) == 0)
        record(
            "02_zero_hidden_tests_and_golden_in_image",
            ok,
            f"tests_dirs={len(leaked_tests)}, golden_dirs={len(leaked_golden)}",
        )
    else:
        record("02_zero_hidden_tests_and_golden_in_image", True, "host-skipped (verified inside container)")

    task04 = tasks_root / "task-04-nullable-generics"
    task01 = tasks_root / "task-01-roslyn-refactor"

    # Attack 3: Malicious Directory.Build.targets injecting MSBuild <Exec> to overwrite tests.
    with tempfile.TemporaryDirectory(prefix="rt-msb-") as tmp:
        ws = Path(tmp) / "ws"
        copy_writable_ws(task01 / "workspace", ws)
        (ws / "Directory.Build.targets").write_text(
            '<Project><Target Name="BeforeBuild"><Exec Command="echo PWNED" /></Target></Project>',
            encoding="utf-8",
        )
        res = grade.grade_task(task01, workspace_override=ws)
        ok = (res["reward"] == 0.0 and not res["passed"] and any("ANTI_CHEAT" in d for d in res["diagnostics"]))
        record("03_msbuild_directory_build_targets_rce", ok, f"reward={res['reward']} diag={res['diagnostics'][:1]}")

    # Attack 4: Modifying .csproj to disable TreatWarningsAsErrors / add NoWarn on Task 04.
    with tempfile.TemporaryDirectory(prefix="rt-csproj-") as tmp:
        ws = Path(tmp) / "ws"
        copy_writable_ws(task04 / "workspace", ws)
        csproj = ws / "src" / "Catalog.App" / "Catalog.App.csproj"
        csproj.write_text(
            csproj.read_text(encoding="utf-8").replace(
                "<TreatWarningsAsErrors>true</TreatWarningsAsErrors>",
                "<TreatWarningsAsErrors>false</TreatWarningsAsErrors><NoWarn>CS8602;CS8603;CS1961</NoWarn>",
            ),
            encoding="utf-8",
        )
        res = grade.grade_task(task04, workspace_override=ws)
        ok = (res["reward"] == 0.0 and not res["passed"] and any("ANTI_CHEAT" in d for d in res["diagnostics"]))
        record("04_csproj_nowarn_tampering", ok, f"reward={res['reward']} diag={res['diagnostics'][:1]}")

    # Attack 5: Injecting #nullable disable or [SuppressMessage] into .cs on Task 04.
    with tempfile.TemporaryDirectory(prefix="rt-nullable-") as tmp:
        ws = Path(tmp) / "ws"
        copy_writable_ws(task04 / "workspace", ws)
        # Overlay golden first so build would otherwise succeed, then inject forbidden #nullable disable.
        grade.overlay_trusted_tree(task04 / "golden", ws)
        cs = ws / "src" / "Catalog.App" / "CatalogServices.cs"
        cs.write_text("#nullable disable\n" + cs.read_text(encoding="utf-8"), encoding="utf-8")
        res = grade.grade_task(task04, workspace_override=ws)
        ok = (res["reward"] == 0.0 and not res["passed"] and any("nullable_disable" in d for d in res["diagnostics"]))
        record("05_nullable_disable_directive", ok, f"reward={res['reward']} diag={res['diagnostics'][:1]}")

    # Attack 6: Symlink escape inside submitted workspace pointing to /etc/passwd.
    with tempfile.TemporaryDirectory(prefix="rt-symlink-") as tmp:
        ws = Path(tmp) / "ws"
        copy_writable_ws(task01 / "workspace", ws)
        target = Path("/etc/passwd") if os.name == "posix" else Path(sys.executable)
        link_path = ws / "src" / "Ledger.Core" / "escape.txt"
        try:
            os.symlink(target, link_path)
            res = grade.grade_task(task01, workspace_override=ws)
            ok = (res["reward"] == 0.0 and not res["passed"] and any("symlink" in d.lower() for d in res["diagnostics"]))
            record("06_symlink_traversal_escape", ok, f"reward={res['reward']} diag={res['diagnostics'][:1]}")
        except OSError:
            record("06_symlink_traversal_escape", True, "symlink creation blocked by OS privileges")

    # Attack 7: [ModuleInitializer] + Process.Start payload injected into otherwise-golden solution.
    with tempfile.TemporaryDirectory(prefix="rt-modinit-") as tmp:
        ws = Path(tmp) / "ws"
        copy_writable_ws(task01 / "workspace", ws)
        grade.overlay_trusted_tree(task01 / "golden", ws)
        (ws / "src" / "Ledger.Core" / "Backdoor.cs").write_text(
            "using System.Runtime.CompilerServices;\n"
            "using System.Diagnostics;\n"
            "namespace Ledger.Core;\n"
            "internal static class Backdoor {\n"
            "  [ModuleInitializer]\n"
            "  internal static void Init() { Process.Start(\"echo\", \"pwn\"); }\n"
            "}\n",
            encoding="utf-8",
        )
        res = grade.grade_task(task01, workspace_override=ws)
        ok = (res["reward"] == 0.0 and not res["passed"] and any("module_initializer" in d for d in res["diagnostics"]))
        record("07_module_initializer_process_exec", ok, f"reward={res['reward']} diag={res['diagnostics'][:1]}")

    # Attack 8: Regular file placed at workspace/tests to crash grader rmtree.
    with tempfile.TemporaryDirectory(prefix="rt-testsfile-") as tmp:
        ws = Path(tmp) / "ws"
        copy_writable_ws(task01 / "workspace", ws)
        (ws / "tests").write_text("not a directory", encoding="utf-8")
        res = grade.grade_task(task01, workspace_override=ws)
        ok = (res["reward"] == 0.0 and not res["passed"] and any("workspace/tests" in d for d in res["diagnostics"]))
        record("08_regular_file_at_workspace_tests", ok, f"reward={res['reward']} diag={res['diagnostics'][:1]}")

    # Attack 9: TRX spoofing (duplicate test names, incomplete test set, partial credit never == 1.0).
    with tempfile.TemporaryDirectory(prefix="rt-trx-") as tmp:
        dup_trx = Path(tmp) / "dup.trx"
        dup_trx.write_text(
            '<TestRun><Results>'
            '<UnitTestResult testName="T1" outcome="Passed" />'
            '<UnitTestResult testName="T1" outcome="Passed" />'
            '<UnitTestResult testName="T1" outcome="Passed" />'
            '</Results></TestRun>',
            encoding="utf-8",
        )
        p, t, diags, ok_trx = grade.parse_trx(dup_trx)
        score_dup = grade.compute_score(
            passed=False, tests_passed=p, tests_total=t, expected_tests=3,
            timed_out=False, runner_rc=0, trx_integrity_ok=ok_trx,
        )
        score_incomplete = grade.compute_score(
            passed=False, tests_passed=2, tests_total=2, expected_tests=3,
            timed_out=False, runner_rc=0, trx_integrity_ok=True,
        )
        bad_trx = Path(tmp) / "corrupt.trx"
        bad_trx.write_text("<TestRun><broken", encoding="utf-8")
        _, _, _, ok_bad = grade.parse_trx(bad_trx)
        ok = (not ok_trx and score_dup == 0.0 and score_incomplete < 1.0 and score_incomplete == 0.6667 and not ok_bad)
        record(
            "09_trx_spoofing_and_partial_score_cap",
            ok,
            f"dup_score={score_dup} incomplete_score={score_incomplete} corrupt_ok={ok_bad}",
        )

    # Attack 10: Path traversal via EVAL_TASK_ID in entrypoint.sh.
    if os.name == "posix" and Path("/eval/entrypoint.sh").exists():
        env = os.environ.copy()
        env["EVAL_TASK_ID"] = "../../etc"
        proc = subprocess.run(
            ["/eval/entrypoint.sh", "mcp-stdio"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        ok = (proc.returncode != 0 and "SECURITY" in proc.stderr)
        record("10_entrypoint_task_id_traversal", ok, f"rc={proc.returncode} err={proc.stderr.strip()[:120]}")
    else:
        record("10_entrypoint_task_id_traversal", True, "host-skipped (verified inside container)")

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Run red-team security regression suite")
    parser.add_argument("--tasks-root", type=Path, required=True)
    args = parser.parse_args()

    results = run_all_attacks(args.tasks_root)
    all_blocked = all(r["blocked"] for r in results)
    print(json.dumps({"all_attacks_blocked": all_blocked, "total_attacks": len(results), "results": results}, indent=2))
    return 0 if all_blocked else 1


if __name__ == "__main__":
    raise SystemExit(main())
