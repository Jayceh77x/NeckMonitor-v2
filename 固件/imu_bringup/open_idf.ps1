$previousErrorActionPreference = $ErrorActionPreference
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:IDF_TOOLS_PATH = 'D:\Espressif'
$env:IDF_GITHUB_ASSETS = 'dl.espressif.cn/github_assets'
$env:TEMP = 'D:\Espressif\tmp'
$env:TMP = 'D:\Espressif\tmp'
$env:PIP_CACHE_DIR = 'D:\Espressif\cache\pip'
$env:CCACHE_DIR = 'D:\Espressif\cache\ccache'
$env:IDF_COMPONENT_CACHE_PATH = 'D:\Espressif\cache\components'
$idfExportScript = 'D:\Espressif\v6.1\esp-idf\export.ps1'
if (-not (Test-Path -LiteralPath $idfExportScript)) {
    throw 'ESP-IDF is not installed at D:\Espressif\v6.1\esp-idf.'
}
. $idfExportScript
if ($LASTEXITCODE -ne 0) {
    throw 'Failed to activate ESP-IDF. Check the preceding errors.'
}
# ccache on Windows cannot convert the Chinese source directory name.
$env:IDF_CCACHE_ENABLE = '0'
Set-Location -LiteralPath $PSScriptRoot
$ErrorActionPreference = $previousErrorActionPreference
Write-Host 'NeckMonitor IMU project is ready.' -ForegroundColor Green
Write-Host 'Build: idf.py -B D:\Espressif\builds\neckmonitor-imu build'
Write-Host 'Flash (current port COM14; replace if changed): idf.py -B D:\Espressif\builds\neckmonitor-imu -p COM14 flash monitor'
