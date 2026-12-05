param(
    [ValidateSet('laptop32', 'asus16')][string]$Target,
    [string]$BaseSha,
    [string]$Branch = 'codex/workbench-feature-connectivity',
    [string]$ExpectedMain,
    [switch]$SkipFetch
)

$USER_CONFIG = @{
    RemoteUrl = 'https://github.com/reterwang/automated-group-operations.git'
    ExpectedMain = 'ecaabd2dd9bb18712d1f2544b09989631227795d'
    RunId = 'run_9a35a14b3d78'
    Repositories = @{
        laptop32 = 'C:/Users/admin/OrcaWorkspaces/automated-group-operations'
        asus16 = 'C:/Users/Administrator/OrcaWorkspaces/automated-group-operations'
    }
    PythonRelativePath = 'OrcaDevTools/AutomatedGroupOperations/venv/Scripts/python.exe'
    DryRunPush = $true
    AllowConfiguredMagpieGateway = $true
}

$ErrorActionPreference = 'Stop'
if ($ExpectedMain) { $USER_CONFIG.ExpectedMain = $ExpectedMain }
$env:GIT_TERMINAL_PROMPT = '0'
$env:GCM_INTERACTIVE = 'Never'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()

try {
    if ($BaseSha -notmatch '^[a-f0-9]{40}$') { throw 'Full BaseSha required' }
    $repository = $USER_CONFIG.Repositories[$Target]
    if (-not $repository) { throw 'Configured target required' }
    Set-Location -LiteralPath $repository
    $remote = & git remote get-url origin
    if ($LASTEXITCODE -ne 0 -or $remote -ne $USER_CONFIG.RemoteUrl) { throw 'Canonical origin mismatch' }
    $dirty = & git status --porcelain
    if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Registered checkout is dirty; do not modify it' }
    $main = & git ls-remote origin refs/heads/main
    if ($LASTEXITCODE -ne 0 -or $main -notmatch ('^' + $USER_CONFIG.ExpectedMain + '\s')) { throw 'Remote main changed; Sol decision required' }
    $branchTip = & git ls-remote origin ('refs/heads/' + $Branch)
    if ($LASTEXITCODE -ne 0 -or $branchTip -notmatch ('^' + $BaseSha + '\s')) { throw 'Shared branch tip mismatch' }
    if (-not $SkipFetch) {
        & git fetch --no-tags --no-write-fetch-head origin $BaseSha
        if ($LASTEXITCODE -ne 0) { throw 'Cannot fetch exact shared SHA' }
    }
    $resolved = & git rev-parse ($BaseSha + '^{commit}')
    if ($LASTEXITCODE -ne 0 -or $resolved -ne $BaseSha) { throw 'Shared SHA cannot be resolved' }
    if ($USER_CONFIG.DryRunPush) {
        & git push --dry-run origin ($BaseSha + ':refs/heads/codex/connectivity-preflight-' + $USER_CONFIG.RunId + '-' + $Target)
        if ($LASTEXITCODE -ne 0) { throw 'Development branch dry-run push denied' }
    }
    $python = Join-Path $env:LOCALAPPDATA $USER_CONFIG.PythonRelativePath
    if (-not (Test-Path -LiteralPath $python)) { throw 'Isolated project Python not found' }
    $pythonVersion = & $python --version
    if ($LASTEXITCODE -ne 0) { throw 'Python unavailable' }
    & $python -c 'import flask, pytest, jsonschema, PIL, openpyxl, cryptography, pymysql'
    if ($LASTEXITCODE -ne 0) { throw 'Project imports unavailable' }
    Write-Output 'PREFLIGHT_DEPENDENCIES_OK'
    $nodeVersion = & node --version
    if ($LASTEXITCODE -ne 0) { throw 'Node unavailable' }
    $ErrorActionPreference = 'Continue'
    $codexStatus = (& codex login status 2>&1 | Out-String)
    $codexExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    $agentReadiness = 'cli_login_verified'
    if ($codexExit -ne 0 -or $codexStatus -notmatch '(?i)logged in') {
        $configPath = Join-Path $env:USERPROFILE '.codex/config.toml'
        $configText = Get-Content -LiteralPath $configPath -Raw
        if (-not $USER_CONFIG.AllowConfiguredMagpieGateway -or $configText -notmatch '(?m)^model_provider\s*=\s*"magpie"') {
            throw 'Neither Codex login nor configured Magpie provider verified'
        }
        $gateway = & magpie status --json | ConvertFrom-Json
        if ($LASTEXITCODE -ne 0 -or $gateway.running -ne $true) { throw 'Configured Magpie gateway unavailable' }
        $agentReadiness = 'configured_magpie_gateway_running_worker_turn_pending'
    }
    $identity = & whoami
    $dirtyAfter = & git status --porcelain
    if ($LASTEXITCODE -ne 0 -or $dirtyAfter) { throw 'Checkout changed during preflight' }
    Write-Output ('PREFLIGHT_OK target=' + $Target + ' user=' + $identity + ' machine=' + $env:COMPUTERNAME + ' sha=' + $resolved + ' python=' + $pythonVersion + ' node=' + $nodeVersion + ' agent=' + $agentReadiness + ' git_read=verified git_write=dry_run_verified checkout=clean')
} catch {
    Write-Output ('PREFLIGHT_FAIL target=' + $Target + ' reason=' + $_.Exception.Message)
    exit 1
}
