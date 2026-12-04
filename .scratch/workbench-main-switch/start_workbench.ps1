param(
    [string]$PythonExecutable,
    [string]$DeploymentFile,
    [switch]$DryRun,
    [switch]$Start
)

$USER_CONFIG = @{
    PythonExecutable = $null
    DeploymentFile = Join-Path $PSScriptRoot 'main-runtime/deployment.json'
    DryRun = $true
}

$ErrorActionPreference = 'Stop'
if ($Start.IsPresent -and $DryRun.IsPresent) { throw 'Choose either Start or DryRun' }
if (-not $DeploymentFile) { $DeploymentFile = $USER_CONFIG.DeploymentFile }
$configPath = (Resolve-Path -LiteralPath $DeploymentFile -ErrorAction Stop).Path
if (-not $PythonExecutable) {
    $deployment = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $PythonExecutable = if ($USER_CONFIG.PythonExecutable) { $USER_CONFIG.PythonExecutable } else { $deployment.python_executable }
}
$pythonPath = (Resolve-Path -LiteralPath $PythonExecutable -ErrorAction Stop).Path
$launcherPath = Join-Path ([System.IO.Path]::GetDirectoryName($configPath)) 'start_workbench.py'
if (-not (Test-Path -LiteralPath $launcherPath -PathType Leaf)) { throw 'Main workbench launcher is unavailable' }
$launchArguments = @('-B', '-X', 'utf8', $launcherPath, '--config', $configPath)
$preview = if ($Start.IsPresent) { $false } elseif ($PSBoundParameters.ContainsKey('DryRun')) { $DryRun.IsPresent } else { $USER_CONFIG.DryRun }
if (-not $preview) { $launchArguments += '--start' }
& $pythonPath @launchArguments
if ($LASTEXITCODE -ne 0) { throw 'Workbench startup failed; check the local runtime logs' }
