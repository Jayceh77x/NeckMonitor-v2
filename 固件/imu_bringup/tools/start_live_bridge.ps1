param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$runtime = 'D:\Espressif\local-integration\neckmonitor'
$python = 'D:\Espressif\python_env\neckmonitor-cloud\Scripts\python.exe'
$runner = Join-Path $PSScriptRoot 'live_serial_bridge.py'
$statePath = Join-Path $runtime 'live-bridge-process.json'
$owned = $null
if (Test-Path -LiteralPath $statePath) {
    $state = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
    $candidate = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$state.pid)"
    if ($candidate -and $candidate.Name -eq 'python.exe' -and
        $candidate.CommandLine -and $candidate.CommandLine.Contains($runner)) {
        $owned = $candidate
        foreach ($listener in @(Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue)) {
            $child = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$listener.OwningProcess)"
            if ($child -and $child.CommandLine -and $child.CommandLine.Contains($runner) -and
                ($child.ProcessId -eq $candidate.ProcessId -or $child.ParentProcessId -eq $candidate.ProcessId)) {
                $owned = $child
                break
            }
        }
    }
}
if ($Stop) {
    if ($owned) {
        Stop-Process -Id $owned.ProcessId
        Get-Process -Id $owned.ProcessId -ErrorAction SilentlyContinue | Wait-Process -Timeout 5
        Write-Output 'Live serial bridge stopped; restoring firmware quiet mode on COM14.'
        & $python -B $runner --quiet-only --port COM14
        if ($LASTEXITCODE -ne 0) {
            throw 'Bridge stopped, but firmware quiet mode was not confirmed. Check COM14 and USB before a power measurement.'
        }
    } else { Write-Output 'No matching live serial bridge process is running.' }
    exit 0
}
if (-not (Test-Path -LiteralPath $python)) { throw 'Missing D-drive Python environment.' }
& $python -B (Join-Path $PSScriptRoot 'configure_live_frontend.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not configure the isolated live preview.' }
& (Join-Path $PSScriptRoot 'start_local_frontend.ps1')
if ($owned) {
    @{pid=$owned.ProcessId; runner=$runner; started_at=(Get-Date -Format o)} |
        ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $statePath
    Write-Output 'Live serial bridge is already running: http://127.0.0.1:8765/status'
    exit 0
}
if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $runner)) {
    throw 'Missing bridge or D-drive Python environment.'
}
if (Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue) {
    throw 'Port 8765 is occupied by another process; no process was stopped.'
}
New-Item -ItemType Directory -Force -Path "$runtime\logs","$runtime\tmp" | Out-Null
$env:TEMP = "$runtime\tmp"
$env:TMP = $env:TEMP
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$process = Start-Process -FilePath $python -ArgumentList @('-u', "`"$runner`"") `
    -WorkingDirectory $runtime -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput "$runtime\logs\live-bridge.stdout.log" `
    -RedirectStandardError "$runtime\logs\live-bridge.stderr.log"
@{pid=$process.Id; runner=$runner; started_at=(Get-Date -Format o)} |
    ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $statePath
$deadline = (Get-Date).AddSeconds(15)
$server = $null
do {
    foreach ($listener in @(Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue)) {
        $candidate = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$listener.OwningProcess)"
        if ($candidate -and $candidate.CommandLine -and $candidate.CommandLine.Contains($runner) -and
            ($candidate.ProcessId -eq $process.Id -or $candidate.ParentProcessId -eq $process.Id)) {
            $server = $candidate
            break
        }
    }
    if ($server) { break }
    if ($process.HasExited) { throw "Bridge exited. Inspect $runtime\logs\live-bridge.stderr.log." }
    Start-Sleep -Milliseconds 250
} while ((Get-Date) -lt $deadline)
if (-not $server) { throw "Bridge did not listen within 15 seconds. Inspect $runtime\logs." }
@{pid=$server.ProcessId; runner=$runner; started_at=(Get-Date -Format o)} |
    ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $statePath
Write-Output "Live bridge running (PID $($server.ProcessId)). Open http://127.0.0.1:5173/ and refresh once."
Write-Output 'USB data preview: http://127.0.0.1:8765/status'
