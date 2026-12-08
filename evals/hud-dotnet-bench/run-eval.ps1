[CmdletBinding()]
param(
    [string]$Image = "dotnetdevmcp-eval:latest",
    [string]$TasksDir = "",
    [switch]$SkipBuild,
    [string]$OutputJson = ""
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = (Resolve-Path (Join-Path $scriptDir "..\..")).Path
if ([string]::IsNullOrWhiteSpace($TasksDir)) {
    $TasksDir = (Resolve-Path (Join-Path $scriptDir "tasks")).Path
} else {
    $TasksDir = (Resolve-Path $TasksDir).Path
}

if (-not $SkipBuild) {
    Write-Host "[hud-dotnet-bench] Building container image $Image ..."
    $probe = Get-Item -Force (Join-Path $repoRoot "Directory.Packages.props")
    $isReparse = ($probe.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0

    if ($isReparse) {
        # OneDrive cloud-file reparse points can trigger BuildKit "invalid file request" on Windows.
        # Stage a clean local context under %TEMP% without reparse attributes.
        $stageDir = Join-Path ([System.IO.Path]::GetTempPath()) ("hud-eval-ctx-" + [System.Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Force $stageDir | Out-Null
        try {
            foreach ($f in @("Directory.Build.props", "Directory.Packages.props", "README.md", "icon.png")) {
                $srcFile = Join-Path $repoRoot $f
                if (Test-Path $srcFile) { Copy-Item $srcFile (Join-Path $stageDir $f) }
            }
            $null = robocopy (Join-Path $repoRoot "src") (Join-Path $stageDir "src") /E /XD bin obj .git .vs /NFL /NDL /NJH /NJS /NC /NS
            $null = robocopy (Join-Path $repoRoot "evals\hud-dotnet-bench") (Join-Path $stageDir "evals\hud-dotnet-bench") /E /XD bin obj .git .vs TestResults /NFL /NDL /NJH /NJS /NC /NS
            docker build -f (Join-Path $stageDir "evals\hud-dotnet-bench\Dockerfile.eval") -t $Image $stageDir
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally {
            Remove-Item -Recurse -Force $stageDir -ErrorAction SilentlyContinue
        }
    } else {
        docker build -f (Join-Path $scriptDir "Dockerfile.eval") -t $Image $repoRoot
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}

Write-Host "[hud-dotnet-bench] Running offline (--network none) baseline vs golden verification matrix..."
$mountSpec = "${TasksDir}:/mounted-tasks:ro"

$raw = docker run --rm `
    --network none `
    --memory 4g `
    --memory-swap 4g `
    --pids-limit 512 `
    --cap-drop ALL `
    --security-opt no-new-privileges `
    -e EVAL_TASKS_ROOT=/mounted-tasks `
    -v $mountSpec `
    $Image verify-all

$exitCode = $LASTEXITCODE
if (-not [string]::IsNullOrWhiteSpace($OutputJson)) {
    [System.IO.File]::WriteAllText($OutputJson, ($raw -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))
}

$raw | Write-Host
exit $exitCode
