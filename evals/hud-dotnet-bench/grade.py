#!/usr/bin/env python3
"""
Hardened deterministic MCP RL evaluation grader for hud-dotnet-bench.

Emits strict machine-readable JSON per task:
{"task_id":"...","reward":0.0..1.0,"passed":true|false,"tests_passed":N,"tests_total":M,"duration_ms":D,"diagnostics":[]}

Security & Anti-Cheat Invariants:
- Zero external dependencies (Python 3 stdlib only); 100% offline under Docker --network none.
- Symlink/reparse-point rejection + file count (256) and snapshot byte (16 MiB) caps.
- Trusted project-file locking: untrusted submissions cannot inject or tamper with
  .csproj, .sln, .props, .targets, NuGet.Config, .editorconfig, or .runsettings.
- Static C# anti-cheat: blocks [ModuleInitializer], System.Diagnostics.Process, TRX/eval
  path tampering, and (when require_zero_warnings=true) #pragma/#nullable/SuppressMessage.
- Single monotonic deadline across all stages with full process-group teardown on timeout.
- Strict TRX identity/uniqueness validation + reward=1.0 reserved exclusively for passed=true.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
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

MAX_SUBMISSION_FILES = 256
MAX_SUBMISSION_BYTES = 16 * 1024 * 1024  # 16 MiB
MAX_PROCESS_OUTPUT_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_TRX_BYTES = 5 * 1024 * 1024  # 5 MiB

IGNORED_DIRS = {"bin", "obj", "TestResults", ".git", ".vs"}

LOCKED_FILENAMES = {
    "directory.build.props",
    "directory.build.targets",
    "directory.packages.props",
    "nuget.config",
    ".editorconfig",
    "global.json",
}
LOCKED_EXTENSIONS = {".csproj", ".fsproj", ".vbproj", ".props", ".targets", ".sln", ".runsettings", ".proj"}

ALWAYS_FORBIDDEN_CS_PATTERNS = [
    ("module_initializer", re.compile(r"\[\s*(?:global::)?(?:System\.Runtime\.CompilerServices\.)?ModuleInitializer(?:Attribute)?\b")),
    ("process_execution", re.compile(r"\b(?:System\.Diagnostics\.Process\b|ProcessStartInfo\b|Process\.Start\b|new\s+Process\s*\()")),
    ("grader_path_tamper", re.compile(r"(?:hud-grade-|eval\.trx|/eval/grade\.py|/eval/tasks)", re.IGNORECASE)),
]

ZERO_WARNING_FORBIDDEN_PATTERNS = [
    ("pragma_warning_disable", re.compile(r"#\s*pragma\s+warning\s+disable", re.IGNORECASE)),
    ("nullable_disable", re.compile(r"#\s*nullable\s+(?:disable|restore)", re.IGNORECASE)),
    ("suppress_message", re.compile(r"\bSuppressMessage(?:Attribute)?\b")),
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_locked_build_file(path: Path) -> bool:
    name_l = path.name.lower()
    if name_l in LOCKED_FILENAMES:
        return True
    return path.suffix.lower() in LOCKED_EXTENSIONS


def safe_copy_trusted_tree(src: Path, dst: Path) -> None:
    """Copy a trusted task directory without following symlinks."""
    dst.mkdir(parents=True, exist_ok=True)
    for root_str, dirs, files in os.walk(src, followlinks=False):
        root = Path(root_str)
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        rel_root = root.relative_to(src)
        target_root = dst / rel_root
        target_root.mkdir(parents=True, exist_ok=True)
        for d in list(dirs):
            if (root / d).is_symlink():
                raise ValueError(f"SECURITY: symlink directory rejected in trusted tree: {rel_root / d}")
        for f in files:
            src_file = root / f
            if src_file.is_symlink():
                raise ValueError(f"SECURITY: symlink file rejected in trusted tree: {rel_root / f}")
            shutil.copy2(src_file, target_root / f)


def stage_untrusted_submission(
    submission_dir: Path,
    trusted_starter: Path,
    ep_workspace: Path,
    allow_csproj_edits: bool = False,
) -> list[str]:
    """
    Validate an untrusted agent submission and safely apply ONLY non-locked source edits
    onto a clean copy of the trusted starter workspace. Rejects symlinks, special files,
    oversized submissions, and MSBuild/config tampering.
    """
    violations: list[str] = []
    file_count = 0
    total_bytes = 0

    # Index trusted starter locked build files by relative posix path -> sha256.
    trusted_locked: dict[str, str] = {}
    for root_str, dirs, files in os.walk(trusted_starter, followlinks=False):
        root = Path(root_str)
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for f in files:
            p = root / f
            rel = p.relative_to(trusted_starter).as_posix()
            if is_locked_build_file(p):
                trusted_locked[rel] = sha256_bytes(p.read_bytes())

    # Validate submission tree strictly with followlinks=False.
    source_files_to_copy: list[tuple[Path, Path]] = []
    for root_str, dirs, files in os.walk(submission_dir, followlinks=False):
        root = Path(root_str)
        rel_root = root.relative_to(submission_dir)

        # Reject symlinked directories before descending.
        clean_dirs: list[str] = []
        for d in dirs:
            if d in IGNORED_DIRS:
                continue
            dpath = root / d
            if dpath.is_symlink():
                violations.append(f"SECURITY: symlink directory rejected: {(rel_root / d).as_posix()}")
                continue
            if rel_root == Path(".") and d == "tests":
                # Never accept agent-provided tests/ directory.
                continue
            clean_dirs.append(d)
        dirs[:] = clean_dirs

        for f in files:
            fpath = root / f
            rel_path = rel_root / f
            rel_posix = rel_path.as_posix()

            # Reject agent-placed file named 'tests' at workspace root (would collide with overlay).
            if rel_posix == "tests":
                violations.append("SECURITY: regular file at workspace/tests rejected")
                continue

            if fpath.is_symlink():
                violations.append(f"SECURITY: symlink file rejected: {rel_posix}")
                continue

            try:
                st = os.lstat(fpath)
            except OSError as exc:
                violations.append(f"SECURITY: unreadable entry {rel_posix}: {exc}")
                continue

            if not stat.S_ISREG(st.st_mode):
                violations.append(f"SECURITY: non-regular file rejected: {rel_posix}")
                continue

            file_count += 1
            total_bytes += st.st_size
            if file_count > MAX_SUBMISSION_FILES:
                violations.append(f"SECURITY: submission exceeds file cap ({MAX_SUBMISSION_FILES})")
                return violations
            if total_bytes > MAX_SUBMISSION_BYTES:
                violations.append(f"SECURITY: submission exceeds byte cap ({MAX_SUBMISSION_BYTES} bytes)")
                return violations

            if is_locked_build_file(fpath) and not allow_csproj_edits:
                expected_hash = trusted_locked.get(rel_posix)
                actual_hash = sha256_bytes(fpath.read_bytes())
                if expected_hash is None or actual_hash != expected_hash:
                    violations.append(f"ANTI_CHEAT: untrusted MSBuild/config file injected or modified: {rel_posix}")
                continue

            source_files_to_copy.append((fpath, ep_workspace / rel_path))

    if violations:
        return violations

    # Remove deleted starter .cs files if absent from submission, then copy submitted regular files.
    submitted_rels = {dst.relative_to(ep_workspace).as_posix() for _, dst in source_files_to_copy}
    for root_str, dirs, files in os.walk(ep_workspace, followlinks=False):
        root = Path(root_str)
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for f in files:
            ep_f = root / f
            if ep_f.suffix.lower() == ".cs":
                rel_posix = ep_f.relative_to(ep_workspace).as_posix()
                if rel_posix not in submitted_rels:
                    ep_f.unlink()

    for src_f, dst_f in source_files_to_copy:
        dst_f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_f, dst_f)

    return []


def overlay_trusted_tree(src: Path, dst: Path) -> None:
    for root_str, dirs, files in os.walk(src, followlinks=False):
        root = Path(root_str)
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for f in files:
            p = root / f
            if p.is_symlink():
                raise ValueError(f"SECURITY: symlink rejected in overlay: {p}")
            rel = p.relative_to(src)
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)


def check_anti_cheat_source(workspace: Path, require_zero_warnings: bool) -> list[str]:
    violations: list[str] = []
    for root_str, dirs, files in os.walk(workspace, followlinks=False):
        root = Path(root_str)
        dirs[:] = [d for d in dirs if d not in (IGNORED_DIRS | {"tests"})]
        for f in files:
            path = root / f
            if path.suffix.lower() != ".cs":
                continue
            rel = path.relative_to(workspace).as_posix()
            text = path.read_text(encoding="utf-8", errors="replace")

            for rule_name, pat in ALWAYS_FORBIDDEN_CS_PATTERNS:
                if pat.search(text):
                    violations.append(f"ANTI_CHEAT[{rule_name}]: forbidden construct in {rel}")

            if require_zero_warnings:
                for rule_name, pat in ZERO_WARNING_FORBIDDEN_PATTERNS:
                    if pat.search(text):
                        violations.append(f"ANTI_CHEAT[{rule_name}]: warning/nullable suppression in {rel}")
    return violations[:12]


def make_tree_readonly_posix(root: Path) -> None:
    if os.name != "posix":
        return
    for cur_str, dirs, files in os.walk(root, topdown=False, followlinks=False):
        cur = Path(cur_str)
        for f in files:
            try:
                os.chmod(cur / f, 0o444)
            except OSError:
                pass
        for d in dirs:
            try:
                os.chmod(cur / d, 0o555)
            except OSError:
                pass
    try:
        os.chmod(root, 0o555)
    except OSError:
        pass


def restore_tree_writable_posix(root: Path) -> None:
    if os.name != "posix" or not root.exists():
        return
    for cur_str, dirs, files in os.walk(root, topdown=True, followlinks=False):
        cur = Path(cur_str)
        try:
            os.chmod(cur, 0o755)
        except OSError:
            pass
        for f in files:
            try:
                os.chmod(cur / f, 0o644)
            except OSError:
                pass


def kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_cmd_bounded(
    cmd: list[str],
    cwd: Path,
    deadline: float,
    env: dict[str, str],
) -> tuple[int, str, bool]:
    remaining = deadline - time.monotonic()
    if remaining <= 0.5:
        return 124, "TIMEOUT: monotonic grading budget exhausted", True

    popen_kwargs: dict = {
        "cwd": str(cwd),
        "env": env,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    else:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        raw_out, _ = proc.communicate(timeout=remaining)
        text = raw_out[:MAX_PROCESS_OUTPUT_BYTES].decode("utf-8", errors="replace")
        return proc.returncode, text, False
    except subprocess.TimeoutExpired:
        kill_process_tree(proc)
        try:
            raw_out, _ = proc.communicate(timeout=5)
            text = raw_out[:MAX_PROCESS_OUTPUT_BYTES].decode("utf-8", errors="replace")
        except Exception:
            text = ""
        return 124, text + "\nTIMEOUT: command exceeded monotonic grading deadline", True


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


def parse_trx(trx_path: Path, redact_diagnostics: bool = False) -> tuple[int, int, list[str], bool]:
    """
    Parse TRX strictly. Returns (tests_passed, tests_total, diagnostics, integrity_ok).
    Rejects oversized/corrupt XML, duplicate test names, and non-terminal outcomes.
    """
    if not trx_path.exists():
        return 0, 0, ["TRX report not generated"], False

    if trx_path.stat().st_size > MAX_TRX_BYTES:
        return 0, 0, [f"SECURITY: TRX report exceeds {MAX_TRX_BYTES} bytes"], False

    try:
        tree = ET.parse(trx_path)
    except (ET.ParseError, OSError) as exc:
        return 0, 0, [f"TRX_PARSE_ERROR: {str(exc)[:180]}"], False

    root = tree.getroot()
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    seen_tests: set[str] = set()
    passed = 0
    total = 0
    failures: list[str] = []
    integrity_ok = True

    for result in root.findall(f".//{ns}UnitTestResult"):
        test_name = (result.attrib.get("testName") or "").strip()
        outcome = (result.attrib.get("outcome") or "").strip()
        if not test_name:
            integrity_ok = False
            failures.append("TRX_INTEGRITY: UnitTestResult missing testName")
            continue

        if test_name in seen_tests:
            integrity_ok = False
            failures.append(f"TRX_INTEGRITY: duplicate testName '{test_name}'")
            continue
        seen_tests.add(test_name)

        if outcome == "Passed":
            total += 1
            passed += 1
        elif outcome in {"Failed", "Timeout", "Aborted", "Error"}:
            total += 1
            if redact_diagnostics:
                failures.append(f"TEST_FAILED[{total}]: outcome={outcome}")
            else:
                msg_el = result.find(f".//{ns}Message")
                raw_msg = (msg_el.text or "").strip() if msg_el is not None else ""
                lines = [ln.strip() for ln in raw_msg.splitlines() if ln.strip()]
                first_line = lines[0] if lines else outcome
                failures.append(f"FAIL {test_name}: {first_line[:180]}")
        else:
            # NotExecuted / Inconclusive / Skipped never earns credit and invalidates full pass.
            integrity_ok = False
            total += 1
            failures.append(f"TRX_NON_TERMINAL: outcome={outcome}")

    return passed, total, failures[:12], integrity_ok


def compute_score(
    *,
    passed: bool,
    tests_passed: int,
    tests_total: int,
    expected_tests: int,
    timed_out: bool,
    runner_rc: int,
    trx_integrity_ok: bool,
) -> float:
    """
    Strict scoring invariant:
    - reward == 1.0 ONLY when passed is True.
    - Partial credit uses denominator max(tests_total, expected_tests) and clamps <= 0.9999.
    - Runner crashes (rc not in (0, 1)), timeouts, or TRX integrity violations score 0.0.
    """
    if passed:
        return 1.0
    if timed_out or not trx_integrity_ok or runner_rc not in (0, 1) or tests_total <= 0:
        return 0.0
    denom = max(tests_total, expected_tests) if expected_tests > 0 else tests_total
    if denom <= 0:
        return 0.0
    return min(0.9999, round(tests_passed / denom, 4))


def find_props_root(task_dir: Path) -> Path | None:
    for candidate in (task_dir.parent, task_dir):
        if (candidate / "Directory.Build.props").exists() and (candidate / "Directory.Packages.props").exists():
            return candidate
    return None


def make_result(
    task_id: str,
    reward: float,
    passed: bool,
    tests_passed: int,
    tests_total: int,
    start: float,
    diagnostics: list[str],
    stage: str,
    include_stage: bool = False,
) -> dict:
    payload = {
        "task_id": task_id,
        "reward": reward,
        "passed": passed,
        "tests_passed": tests_passed,
        "tests_total": tests_total,
        "duration_ms": int((time.perf_counter() - start) * 1000),
        "diagnostics": diagnostics,
    }
    if include_stage:
        payload["_stage"] = stage
    return payload


def grade_task(
    task_dir: Path,
    workspace_override: Path | None = None,
    patch_dir: Path | None = None,
    apply_golden: bool = False,
    timeout_override: int | None = None,
    nuget_cache: Path | None = None,
    redact_diagnostics: bool = False,
    include_stage: bool = False,
) -> dict:
    start = time.perf_counter()
    task_json_path = task_dir / "task.json"
    if not task_json_path.exists():
        raise FileNotFoundError(f"Missing task.json in {task_dir}")

    meta = json.loads(task_json_path.read_text(encoding="utf-8"))
    task_id: str = meta["task_id"]
    eval_cfg: dict = meta.get("evaluation", {})
    init_cfg: dict = meta.get("initial_state", {})
    timeout_seconds = timeout_override or int(meta.get("timeout_seconds", 120))
    deadline = time.monotonic() + timeout_seconds
    expected_tests = int(eval_cfg.get("expected_tests", 0))
    require_zero_warnings = bool(eval_cfg.get("require_zero_warnings", False))
    allow_csproj_edits = bool(eval_cfg.get("allow_csproj_edits", False))
    test_project_rel = str(eval_cfg.get("test_project", "")).strip()

    trusted_starter = task_dir / "workspace"
    tests_src = task_dir / "tests"
    golden_src = task_dir / "golden"

    if not trusted_starter.exists() or not tests_src.exists():
        return make_result(
            task_id, 0.0, False, 0, expected_tests, start,
            [f"Task definition incomplete in {task_dir}"], "staging", include_stage,
        )

    if not test_project_rel:
        return make_result(
            task_id, 0.0, False, 0, expected_tests, start,
            ["Task missing evaluation.test_project in task.json"], "staging", include_stage,
        )

    if workspace_override is not None and not workspace_override.exists():
        return make_result(
            task_id, 0.0, False, 0, expected_tests, start,
            [f"Workspace directory not found: {workspace_override}"], "staging", include_stage,
        )

    tmp_dir = Path(tempfile.mkdtemp(prefix=f"hud-grade-{task_id}-"))
    try:
        ep_workspace = tmp_dir / "workspace"
        ep_workspace.mkdir(parents=True, exist_ok=True)

        props_root = find_props_root(task_dir)
        if props_root is not None:
            shutil.copy2(props_root / "Directory.Build.props", tmp_dir / "Directory.Build.props")
            shutil.copy2(props_root / "Directory.Packages.props", tmp_dir / "Directory.Packages.props")

        # Always start from a clean writable copy of the trusted starter workspace.
        try:
            safe_copy_trusted_tree(trusted_starter, ep_workspace)
            restore_tree_writable_posix(ep_workspace)
        except Exception as exc:
            return make_result(
                task_id, 0.0, False, 0, expected_tests, start,
                [f"STAGING_ERROR: {str(exc)[:180]}"], "staging", include_stage,
            )

        # If an untrusted agent workspace is provided, validate & overlay ONLY allowed files.
        if workspace_override is not None:
            staging_errors = stage_untrusted_submission(
                workspace_override, trusted_starter, ep_workspace, allow_csproj_edits=allow_csproj_edits
            )
            if staging_errors:
                return make_result(
                    task_id, 0.0, False, 0, expected_tests, start,
                    staging_errors, "anti_cheat", include_stage,
                )

        if apply_golden:
            if not golden_src.exists():
                return make_result(
                    task_id, 0.0, False, 0, expected_tests, start,
                    [f"Golden directory not found: {golden_src}"], "staging", include_stage,
                )
            overlay_trusted_tree(golden_src, ep_workspace)

        if patch_dir is not None:
            patch_errors = stage_untrusted_submission(
                patch_dir, trusted_starter, ep_workspace, allow_csproj_edits=allow_csproj_edits
            )
            if patch_errors:
                return make_result(
                    task_id, 0.0, False, 0, expected_tests, start,
                    patch_errors, "anti_cheat", include_stage,
                )

        # Unconditional static C# anti-cheat preflight.
        ac_violations = check_anti_cheat_source(ep_workspace, require_zero_warnings=require_zero_warnings)
        if ac_violations:
            return make_result(
                task_id, 0.0, False, 0, expected_tests, start,
                ac_violations, "anti_cheat", include_stage,
            )

        # Overlay immutable hidden verification tests fresh from trusted task definition.
        ep_tests = ep_workspace / "tests"
        if ep_tests.is_symlink() or ep_tests.is_file():
            ep_tests.unlink()
        elif ep_tests.is_dir():
            shutil.rmtree(ep_tests)
        safe_copy_trusted_tree(tests_src, ep_tests)

        test_csproj = (ep_workspace / test_project_rel).resolve()
        if not test_csproj.exists() or not str(test_csproj).startswith(str(ep_tests.resolve())):
            return make_result(
                task_id, 0.0, False, 0, expected_tests, start,
                [f"Verification test project missing or outside tests/: {test_project_rel}"], "staging", include_stage,
            )

        env = os.environ.copy()
        env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
        env["DOTNET_NOLOGO"] = "1"
        env["DOTNET_SKIP_FIRST_TIME_EXPERIENCE"] = "1"
        env["MSBUILDDISABLENODEREUSE"] = "1"

        resolved_cache = nuget_cache
        if resolved_cache is None:
            env_nuget = env.get("NUGET_PACKAGES")
            if env_nuget and Path(env_nuget).exists():
                resolved_cache = Path(env_nuget)
            elif Path("/nuget").exists():
                resolved_cache = Path("/nuget")

        offline_cfg: Path | None = None
        if resolved_cache is not None and resolved_cache.exists():
            env["NUGET_PACKAGES"] = str(resolved_cache)
            offline_cfg = tmp_dir / "NuGet.Config"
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

        # Build target list: explicit production projects + exact test project.
        prod_projects: list[Path] = []
        for rel_proj in init_cfg.get("projects", []):
            p = (ep_workspace / rel_proj).resolve()
            if p.exists():
                prod_projects.append(p)

        # Step 1: Offline restore from warm local NuGet cache (zero external network).
        restore_targets = prod_projects + [test_csproj]
        for target in restore_targets:
            restore_cmd = [
                "dotnet", "restore", str(target), "--verbosity", "quiet",
                "-p:ImportDirectoryBuildTargets=false",
            ]
            if offline_cfg is not None:
                restore_cmd.extend(["--configfile", str(offline_cfg), "--ignore-failed-sources"])
            rc_restore, out_restore, timed_out = run_cmd_bounded(restore_cmd, ep_workspace, deadline, env)
            if timed_out or rc_restore != 0:
                diags = extract_compiler_diagnostics(out_restore) or [out_restore.strip()[-220:]]
                return make_result(
                    task_id, 0.0, False, 0, expected_tests, start,
                    [d for d in diags if d], "timeout" if timed_out else "restore", include_stage,
                )

        # Lock verification tests/ sources read-only after restore (before compiling/running user code).
        for cs_file in ep_tests.rglob("*.cs"):
            if os.name == "posix":
                try:
                    os.chmod(cs_file, 0o444)
                except OSError:
                    pass

        # Step 2: Deterministic Release build with --no-restore across production + test projects.
        strict_props = ["-p:ImportDirectoryBuildTargets=false"]
        if require_zero_warnings:
            strict_props.extend([
                "-p:Nullable=enable",
                "-p:TreatWarningsAsErrors=true",
                "-p:NoWarn=",
                "-p:WarningsNotAsErrors=",
            ])

        for target in restore_targets:
            build_cmd = ["dotnet", "build", str(target), "-c", "Release", "--no-restore", "-v", "minimal", *strict_props]
            rc_build, out_build, timed_out = run_cmd_bounded(build_cmd, ep_workspace, deadline, env)
            if timed_out or rc_build != 0:
                diags = extract_compiler_diagnostics(out_build)
                if not diags:
                    diags = ["Build failed (see compiler output)"]
                return make_result(
                    task_id, 0.0, False, 0, expected_tests, start,
                    diags, "timeout" if timed_out else "build", include_stage,
                )

        # Step 3: Run xUnit verification suite with --no-build --no-restore into unguessable TRX dir.
        trx_dir = tmp_dir / f"trx-{secrets.token_hex(12)}"
        trx_dir.mkdir(parents=True, exist_ok=True)
        trx_file = trx_dir / "eval.trx"
        remaining_hang = max(10, min(60, int(max(10, (deadline - time.monotonic()) * 0.8))))
        test_cmd = [
            "dotnet", "test", str(test_csproj),
            "-c", "Release",
            "--no-build",
            "--no-restore",
            "--blame-hang-timeout", f"{remaining_hang}s",
            "--logger", "trx;LogFileName=eval.trx",
            "--results-directory", str(trx_dir),
            "--",
            "RunConfiguration.TreatNoTestsAsError=true",
        ]
        rc_test, out_test, timed_out = run_cmd_bounded(test_cmd, ep_workspace, deadline, env)
        tests_passed, tests_total, fail_diags, trx_ok = parse_trx(trx_file, redact_diagnostics=redact_diagnostics)

        if timed_out:
            fail_diags.insert(0, f"TIMEOUT: test suite exceeded {timeout_seconds}s")

        passed = (
            not timed_out
            and trx_ok
            and rc_test == 0
            and tests_total > 0
            and tests_passed == tests_total
            and (expected_tests == 0 or tests_total == expected_tests)
        )

        reward = compute_score(
            passed=passed,
            tests_passed=tests_passed,
            tests_total=tests_total,
            expected_tests=expected_tests,
            timed_out=timed_out,
            runner_rc=rc_test,
            trx_integrity_ok=trx_ok,
        )

        report_total = max(tests_total, expected_tests) if tests_total == 0 else tests_total
        stage = "passed" if passed else ("timeout" if timed_out else ("trx_parse" if not trx_ok else "test"))
        diagnostics = [] if passed else (fail_diags or extract_compiler_diagnostics(out_test))
        return make_result(
            task_id, reward, passed, tests_passed, report_total, start,
            diagnostics, stage, include_stage,
        )
    finally:
        restore_tree_writable_posix(tmp_dir)
        shutil.rmtree(tmp_dir, ignore_errors=True)


def discover_tasks(tasks_root: Path) -> list[Path]:
    return sorted(p.parent for p in tasks_root.glob("*/task.json"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Hardened deterministic .NET 10 MCP RL grader")
    parser.add_argument("--task", type=Path, help="Path to a single task directory containing task.json")
    parser.add_argument("--tasks-root", type=Path, help="Path to directory containing multiple task subdirectories")
    parser.add_argument("--workspace", type=Path, default=None, help="Optional agent-modified workspace directory")
    parser.add_argument("--patch", type=Path, default=None, help="Optional patch directory to overlay onto workspace")
    parser.add_argument("--apply-golden", action="store_true", help="Apply task golden solution before grading")
    parser.add_argument("--verify-matrix", action="store_true", help="Grade baseline (expect reward=0.0) and golden (expect reward=1.0)")
    parser.add_argument("--redact-diagnostics", action="store_true", help="Redact hidden test names and assertions from diagnostics")
    parser.add_argument("--timeout", type=int, default=None, help="Monotonic timeout budget in seconds")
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
                redact_diagnostics=args.redact_diagnostics,
                include_stage=True,
            )
            golden = grade_task(
                task_dir,
                apply_golden=True,
                timeout_override=args.timeout,
                nuget_cache=args.nuget_cache,
                redact_diagnostics=args.redact_diagnostics,
                include_stage=True,
            )
            # Negative control must fail at build or test stage (never restore/timeout/staging error).
            b_stage = baseline.pop("_stage", "")
            g_stage = golden.pop("_stage", "")
            ok = (
                baseline["reward"] == 0.0
                and not baseline["passed"]
                and b_stage in {"build", "test"}
                and golden["reward"] == 1.0
                and golden["passed"]
                and g_stage == "passed"
            )
            if not ok:
                all_ok = False
            matrix.append({
                "task_id": baseline["task_id"],
                "baseline_stage": b_stage,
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
            redact_diagnostics=args.redact_diagnostics,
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
            redact_diagnostics=args.redact_diagnostics,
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
