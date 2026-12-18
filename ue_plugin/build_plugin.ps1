# Builds the PixieBridge editor plugin for one Unreal Engine version.
#
#   .\build_plugin.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.8"
#
# Output: agent\ue_versions\<major.minor>\plugin\PixieBridge  (binaries for Win64)
# The installer bundles agent\ue_versions into {app}\ue_versions. The "Install" button on the
# Pixie home screen (or ue_bp_manage action=install_plugin) copies the build for the selected
# engine version into the user's project\Plugins folder.
#
# Requirements: that engine version installed + Visual Studio with the C++ game workload.
# Only needed for a build shipped with Pixie (5.7, 5.8 and 5.9 today). Users of other UE 5 versions get the plugin built on
# their own PC by agent/plugin_builder.py with the same BuildPlugin command.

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
if (Test-Path $out) { Remove-Item -Recurse -Force $out }

& $uat BuildPlugin "-Plugin=$uplugin" "-Package=$out" "-TargetPlatforms=Win64"
if ($LASTEXITCODE -ne 0) { throw "BuildPlugin failed with exit code $LASTEXITCODE" }

# Intermediate files are not needed at runtime and only bloat the installer.
Remove-Item -Recurse -Force (Join-Path $out "Intermediate") -ErrorAction SilentlyContinue
Get-ChildItem $out -Recurse -Filter *.pdb | Remove-Item -Force

Write-Host "Done: $out" -ForegroundColor Green
