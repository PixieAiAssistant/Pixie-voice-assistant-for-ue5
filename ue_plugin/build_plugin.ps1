# Builds the PixieBridge editor plugin for one Unreal Engine version.
#
#   .\build_plugin.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.8"
#
# Output: agent\ue_versions\<major.minor>\plugin\PixieBridge  (binaries for Win64)
# The installer bundles agent\ue_versions into {app}\ue_versions. The "Install" button on the
# Pixie home screen (or ue_bp_manage action=install_plugin) copies the build for the selected
# engine version into the user's project\Plugins folder.
#
# Requirements: that engine version installed + Visual Studio (or an AutoSDK toolchain, see below) with the C++ toolset.
# Every supported version 5.0 - 5.9 ships its own prebuilt package; users install it without Visual Studio. Rebuild
# this package for a version only when the plugin source or that engine changed.
#
# Build with a toolchain the engine allows: each engine lists its preferred and banned MSVC versions
# (Engine\Config\Windows\Windows_SDK.json or UBT's MicrosoftPlatformSDK.Versions.cs for 5.0-5.3).
# UE 5.9 bans MSVC 14.51 (optimizer miscompile; use 14.50); 5.7 wants 14.44; 5.4-5.6 want 14.38; 5.2-5.3 want
# 14.34; 5.0-5.1 want 14.29. Do not lift a ban in the engine config: UnrealBuildTool's own check protects users.
# Without the right Visual Studio installed, an AutoSDK works: set UE_SDKS_ROOT to a folder with
# HostWin64\Win64\VS2022\<msvc>\... (VS2019 for 5.0-5.1, VS2026 for the 5.9-era engines), bins + include + lib + redist.
# The package's Binaries\Win64\UnrealEditor.modules BuildId must match the engine's
# (Engine\Binaries\Win64\UnrealEditor.modules); test_plugin_compat.py checks the toolchain of every shipped DLL.

param(
    [Parameter(Mandatory = $true)][string]$EngineDir
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$uplugin = Join-Path $root "PixieBridge\PixieBridge.uplugin"
$versionFile = Join-Path $EngineDir "Engine\Build\Build.version"
$uat = Join-Path $EngineDir "Engine\Build\BatchFiles\RunUAT.bat"

if (-not (Test-Path $versionFile)) { throw "Not an Unreal Engine folder: $EngineDir" }
$build = Get-Content $versionFile -Raw | ConvertFrom-Json
$version = "$($build.MajorVersion).$($build.MinorVersion)"
$out = Join-Path $root "..\agent\ue_versions\$version\plugin\PixieBridge"
if (-not (Test-Path (Join-Path $root "..\agent\ue_versions\$version\cheatsheet.md"))) {
    Write-Warning "agent\ue_versions\$version\cheatsheet.md is missing: Pixie will not offer UE $version until it exists (see agent\ue_versions\README.md)."
}

Write-Host "Building PixieBridge for UE $version -> $out" -ForegroundColor Cyan
# Engine 5.0-5.3's installed-build RunUAT calls `dotnet` from PATH without setting its bundled SDK (GetDotnetPath is
# only called on the source-build path), so add the engine's own dotnet to PATH: no global .NET SDK is required.
$bundledDotnet = Get-ChildItem (Join-Path $EngineDir "Engine\Binaries\ThirdParty\DotNet") -Recurse -Filter "dotnet.exe" -ErrorAction SilentlyContinue |
    Select-Object -First 1
if ($bundledDotnet) {
    $env:PATH = $bundledDotnet.DirectoryName + ";" + $env:PATH
    $env:DOTNET_ROOT = $bundledDotnet.DirectoryName
}
if (Test-Path $out) { Remove-Item -Recurse -Force $out }

& $uat BuildPlugin "-Plugin=$uplugin" "-Package=$out" "-TargetPlatforms=Win64"
if ($LASTEXITCODE -ne 0) { throw "BuildPlugin failed with exit code $LASTEXITCODE" }

# Intermediate files are not needed at runtime and only bloat the installer.
Remove-Item -Recurse -Force (Join-Path $out "Intermediate") -ErrorAction SilentlyContinue
Get-ChildItem $out -Recurse -Filter *.pdb | Remove-Item -Force

Write-Host "Done: $out" -ForegroundColor Green
