param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$runtime = 'D:\Espressif\local-integration\neckmonitor'
$runner = Join-Path $PSScriptRoot 'run_local_frontend.mjs'
$statePath = Join-Path $runtime 'frontend-process.json'
$owned = $null
if (Test-Path -LiteralPath $statePath) {
    $state = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
    $candidate = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$state.pid)"
    if ($candidate -and $candidate.Name -eq 'node.exe' -and
        $candidate.CommandLine -and $candidate.CommandLine.Contains($runner)) { $owned = $candidate }
}
if ($Stop) {
    if ($owned) {
        Stop-Process -Id $owned.ProcessId
        Write-Output 'Local integration frontend stopped; backend remains running.'
    } else { Write-Output 'No matching local frontend process is running.' }
    exit 0
}
# Starting the integration page also restores its backend, even when Vite lives.
& (Join-Path $PSScriptRoot 'start_local_backend.ps1')
if ($owned) {
    Write-Output 'Local frontend is already running: http://127.0.0.1:5173/'
    exit 0
}
$listener = Get-NetTCPConnection -State Listen -LocalPort 5173 -ErrorAction SilentlyContinue
if ($listener) { throw 'Port 5173 is occupied; no process was stopped.' }
$node = (Get-Command node.exe -ErrorAction Stop).Source
if (-not (Test-Path -LiteralPath "$runtime\frontend\node_modules\vite\dist\node\index.js")) {
    throw 'Missing prepared frontend/dependencies. See the frontend integration guide.'
}
New-Item -ItemType Directory -Force -Path "$runtime\logs","$runtime\tmp" | Out-Null
$env:TEMP = "$runtime\tmp"
$env:TMP = $env:TEMP
$env:npm_config_cache = 'D:\Espressif\cache\npm'
$process = Start-Process -FilePath $node -ArgumentList @("`"$runner`"") `
    -WorkingDirectory $runtime -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput "$runtime\logs\frontend.stdout.log" `
    -RedirectStandardError "$runtime\logs\frontend.stderr.log"
@{pid=$process.Id; runner=$runner; started_at=(Get-Date -Format o)} |
    ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $statePath
$deadline = (Get-Date).AddSeconds(20)
do {
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 5173 -ErrorAction SilentlyContinue |
        Where-Object { $_.OwningProcess -eq $process.Id })
    if ($listeners.Count -gt 0) {
        Write-Output "Local frontend running (PID $($process.Id)): http://127.0.0.1:5173/"
        exit 0
    }
    if ($process.HasExited) { throw "Frontend exited. Inspect $runtime\logs\frontend.stderr.log." }
    Start-Sleep -Milliseconds 250
} while ((Get-Date) -lt $deadline)
throw "Frontend did not listen within 20 seconds. Inspect $runtime\logs."
