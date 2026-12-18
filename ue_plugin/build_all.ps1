# Rebuilds the prebuilt PixieBridge package for every installed Unreal Engine 5 version.
#
#   .\build_all.ps1                         # find every UE 5.x in E:\, F:\ and Program Files\Epic Games
#   .\build_all.ps1 -Versions 5.7,5.8,5.9   # only these
#   .\build_all.ps1 -VerifyOnly             # no build: just check package shape, linker and BuildId
#   .\build_all.ps1 -Roots "D:\Engines"     # look for engines in another folder (a folder or a parent of UE_x.y)
#
# Every package is built with the MSVC toolset its engine allows and prefers:
#   5.0-5.1 -> 14.29, 5.2-5.3 -> 14.34, 5.4-5.6 -> 14.38, 5.7 -> 14.44, 5.8-5.9 -> 14.50 (UE 5.9 bans 14.51).
# A matching Visual Studio toolset is used when installed; otherwise set UE_SDKS_ROOT to an AutoSDK folder
# (HostWin64\Win64\VS2022\<msvc>\..., VS2019 for 5.0-5.1, VS2026 for some 5.7+ engines) - see README.md.
# The package's Binaries\Win64\UnrealEditor.modules BuildId must equal the engine's; the check runs after every build.

param(
    [string[]]$Versions = @("5.0", "5.1", "5.2", "5.3", "5.4", "5.5", "5.6", "5.7", "5.8", "5.9"),
    [string[]]$Roots = @("E:\", "F:\", "C:\Program Files\Epic Games"),
    [switch]$VerifyOnly
)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$buildScript = Join-Path $root "build_plugin.ps1"

function Get-PackageInfo([string]$Version) {
    $pkg = Join-Path $root "..\agent\ue_versions\$Version\plugin\PixieBridge"
    $dll = Join-Path $pkg "Binaries\Win64\UnrealEditor-PixieBridge.dll"
    $modules = Join-Path $pkg "Binaries\Win64\UnrealEditor.modules"
    $result = [ordered]@{ package = $pkg; exists = $false; linker = ""; build_id = ""; engine_build_id = ""; ok = $false }
    if (-not (Test-Path $dll -PathType Leaf)) { return [pscustomobject]$result }
    $result.exists = $true
    try {
        $bytes = [System.IO.File]::ReadAllBytes($dll)
        $pe = [BitConverter]::ToInt32($bytes, 0x3C)
        $result.linker = "$($bytes[$pe + 26]).$($bytes[$pe + 27])"
    } catch { }
    try {
        $result.build_id = (Get-Content $modules -Raw | ConvertFrom-Json).BuildId
    } catch { }
    return [pscustomobject]$result
}

# version -> engine folder (from every root)
$engines = @{}
foreach ($base in $Roots) {
    if (-not (Test-Path $base)) { continue }
    $candidates = @(Get-Item $base)
    $candidates += @(Get-ChildItem $base -Directory -ErrorAction SilentlyContinue)
    foreach ($dir in $candidates) {
        $vf = Join-Path $dir.FullName "Engine\Build\Build.version"
        if (-not (Test-Path $vf)) { continue }
        try {
            $b = Get-Content $vf -Raw | ConvertFrom-Json
            $key = "$($b.MajorVersion).$($b.MinorVersion)"
            if (-not $engines.ContainsKey($key)) { $engines[$key] = $dir.FullName }
        } catch { }
    }
}

$failed = 0
foreach ($v in $Versions) {
    if (-not $engines.ContainsKey($v)) {
        Write-Host "SKIP  UE ${v}: engine folder not found" -ForegroundColor DarkYellow
        continue
    }
    $engine = $engines[$v]
    if (-not $VerifyOnly) {
        Write-Host "=== Building UE $v ($engine) ===" -ForegroundColor Cyan
        try {
            & $buildScript -EngineDir $engine
        } catch {
            Write-Host "FAIL  UE ${v}: $($_.Exception.Message)" -ForegroundColor Red
            $failed++
            continue
        }
        if ($LASTEXITCODE -ne 0) {
            Write-Host "FAIL  UE ${v}: BuildPlugin exit $LASTEXITCODE" -ForegroundColor Red
            $failed++
            continue
        }
    }
    $info = Get-PackageInfo $v
    if (-not $info.exists) {
        Write-Host "FAIL  UE ${v}: no package at $($info.package)" -ForegroundColor Red
        $failed++
        continue
    }
    $engineModules = Join-Path $engine "Engine\Binaries\Win64\UnrealEditor.modules"
    try { $info.engine_build_id = (Get-Content $engineModules -Raw | ConvertFrom-Json).BuildId } catch { }
    $info.ok = ($info.build_id -and $info.engine_build_id -and ($info.build_id -eq $info.engine_build_id))
    $color = if ($info.ok) { "Green" } else { "Red" }
    $match = if ($info.ok) { "BuildId OK" } else { "BuildId MISMATCH ($($info.build_id) vs $($info.engine_build_id))" }
    Write-Host ("{0}  UE {1}: linker {2}, {3}" -f $(if ($info.ok) { "OK  " } else { "FAIL" }), $v, $info.linker, $match) -ForegroundColor $color
    if (-not $info.ok) { $failed++ }
}
Write-Host ("Done: {0} failed" -f $failed) -ForegroundColor $(if ($failed) { "Red" } else { "Green" })
exit $failed
