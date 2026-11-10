param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$runtime = 'D:\Espressif\local-integration\neckmonitor'
$python = 'D:\Espressif\python_env\neckmonitor-cloud\Scripts\python.exe'
$runner = Join-Path $PSScriptRoot 'run_local_backend.py'
$statePath = Join-Path $runtime 'backend-process.json'

function Get-OwnedBackend {
    if (-not (Test-Path -LiteralPath $statePath)) { return $null }
    $state = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$state.pid)"
    if ($process -and $process.CommandLine -and
        $process.CommandLine.Contains($runner) -and
        $process.Name -eq 'python.exe') {
        # Windows venv python.exe can be a launcher waiting for a child process.
        # Stop the actual listening child so that the port is released as well.
        $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 8080 -ErrorAction SilentlyContinue)
        foreach ($listener in $listeners) {
            $server = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$listener.OwningProcess)"
            if ($server -and $server.CommandLine -and $server.CommandLine.Contains($runner) -and
                ($server.ProcessId -eq $process.ProcessId -or
                 $server.ParentProcessId -eq $process.ProcessId)) { return $server }
        }
        return $process
    }
    return $null
}

$owned = Get-OwnedBackend
if ($Stop) {
    if ($owned) {
        Stop-Process -Id $owned.ProcessId
        Write-Output 'Local bench backend stopped; database and evidence retained on D:.'
    } else { Write-Output 'No matching local bench backend process is running.' }
    exit 0
}
if ($owned) {
    $previousState = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
    @{pid=$owned.ProcessId; runner=$runner; python=$python; started_at=$previousState.started_at} |
        ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $statePath
    Write-Output 'Local backend is already running: http://127.0.0.1:8080/docs'
    exit 0
}
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Missing D-drive backend virtual environment. See the local integration guide.'
}
$listener = Get-NetTCPConnection -State Listen -LocalPort 8080 -ErrorAction SilentlyContinue
if ($listener) { throw 'Port 8080 is occupied by another process; no process was stopped.' }
New-Item -ItemType Directory -Force -Path "$runtime\logs","$runtime\tmp" | Out-Null
$env:TEMP = "$runtime\tmp"
$env:TMP = $env:TEMP
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$process = Start-Process -FilePath $python -ArgumentList @('-u', "`"$runner`"") `
    -WorkingDirectory $runtime -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput "$runtime\logs\backend.stdout.log" `
    -RedirectStandardError "$runtime\logs\backend.stderr.log"
@{pid=$process.Id; runner=$runner; python=$python; started_at=(Get-Date -Format o)} |
    ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $statePath
$deadline = (Get-Date).AddSeconds(15)
$server = $null
do {
    $candidates = @(Get-NetTCPConnection -State Listen -LocalPort 8080 -ErrorAction SilentlyContinue)
    foreach ($candidate in $candidates) {
        $candidateProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$candidate.OwningProcess)"
        if ($candidateProcess -and $candidateProcess.Name -eq 'python.exe' -and
            $candidateProcess.CommandLine -and $candidateProcess.CommandLine.Contains($runner) -and
            ($candidateProcess.ProcessId -eq $process.Id -or $candidateProcess.ParentProcessId -eq $process.Id)) {
            $server = $candidateProcess
            break
        }
    }
    if ($server) { break }
    Start-Sleep -Milliseconds 250
} while ((Get-Date) -lt $deadline)
if (-not $server) { throw "Backend did not listen within 15 seconds. Inspect $runtime\logs." }
# Store the real server rather than the venv launcher, including for later stops.
@{pid=$server.ProcessId; runner=$runner; python=$python; started_at=(Get-Date -Format o)} |
    ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $statePath
Write-Output "Local backend running (PID $($server.ProcessId)): http://127.0.0.1:8080/docs"
Write-Output "Logs: $runtime\logs"
