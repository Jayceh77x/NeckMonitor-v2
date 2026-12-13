param(
    [ValidateSet('Debug','Eco')][string]$Profile='Eco',
    [switch]$Flash,
    [string]$Port='COM14'
)
$ErrorActionPreference='Stop'
$project=Split-Path -Parent $PSScriptRoot
. (Join-Path $project 'open_idf.ps1')
$profileName=$Profile.ToLowerInvariant()
$buildPath="D:/Espressif/builds/neckmonitor-$profileName"
$defaults=(Join-Path $project 'sdkconfig.defaults').Replace('\','/')
if ($Profile -eq 'Eco') { $defaults += ';'+(Join-Path $project 'sdkconfig.eco').Replace('\','/') }
$idf=Join-Path $env:IDF_PATH 'tools/idf.py'
$idfArgs=@('-B',$buildPath,"-DSDKCONFIG=$buildPath/sdkconfig","-DSDKCONFIG_DEFAULTS=$defaults")
& python $idf @idfArgs build
if ($LASTEXITCODE -ne 0) { throw 'Firmware build failed; nothing flashed.' }
if ($Flash) {
    & python $idf @idfArgs '-p' $Port flash
    if ($LASTEXITCODE -ne 0) { throw 'Firmware flash failed.' }
}
