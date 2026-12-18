# Integration tests for PixieBridge in a real, headless Unreal Editor.
#
#   .\run_tests.ps1 -EngineDir "D:\UE_5.8"            # tests the plugin packaged by build_plugin.ps1
#   .\run_tests.ps1 -EngineDir "D:\UE_5.8" -Build     # runs build_plugin.ps1 first
#   .\run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev       # fast loop: incremental build of the source plugin
#   .\run_tests.ps1 -EngineDir "D:\UE_5.8" -NoPlugin  # checks Pixie's fallback without the plugin
#   .\run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev -Live # full editor (has undo): old tools, undo/redo, rollback,
#                                                     # Python guard, materials, Enhanced Input, recipes
#   .\run_tests.ps1 -EngineDir "D:\UE_5.9" -Live -WithRhi  # real renderer: 5.9 materials need it, and the 5.5-5.7
#                                                     # editor crashes during startup with -NullRHI (before test 1)
#   -Filter graph                                     # only tests whose name contains "graph"
#
# What happens:
#   1. A throw-away project is created in Tests\.work (Python + PixieBridge enabled).
#   2. UnrealEditor-Cmd runs ue_tests\pixie_bridge_tests.py through the PythonScript commandlet.
#      The tests call the plugin directly AND go through the real Pixie tool layer
#      (agent\ue_blueprint_tools.py), with Remote Execution replaced by in-process exec.
#   3. Results are read from results.json; the exit code is the number of failed tests.
#
# Nothing touches your own projects. With -NullRHI no window opens (the 5.5-5.7 live tests need -WithRhi, see above).

param(
    [Parameter(Mandatory = $true)][string]$EngineDir,
    [switch]$Build,
    [switch]$Dev,
    [switch]$NoPlugin,
    [switch]$Live,
    [switch]$WithRhi,
    [string]$Filter = ""
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = (Resolve-Path (Join-Path $here "..\..")).Path
$work = Join-Path $here ".work"   # ASCII path on purpose: UE tools dislike non-Latin %TEMP%
$versionFile = Join-Path $EngineDir "Engine\Build\Build.version"
if (-not (Test-Path $versionFile)) { throw "Not an Unreal Engine folder: $EngineDir" }
$ver = Get-Content $versionFile -Raw | ConvertFrom-Json
$version = "$($ver.MajorVersion).$($ver.MinorVersion)"
$editor = Join-Path $EngineDir "Engine\Binaries\Win64\UnrealEditor-Cmd.exe"
$env:VSLANG = "1033"  # English compiler messages in logs

function New-Project([string]$Dir, [bool]$WithPixie) {
    New-Item -ItemType Directory -Force (Join-Path $Dir "Content") | Out-Null
    # EnhancedInput is off by default on UE 5.0: enable it explicitly so the input tests run on every version.
    $plugins = @(@{ Name = "PythonScriptPlugin"; Enabled = $true }, @{ Name = "EnhancedInput"; Enabled = $true })
    if ($WithPixie) { $plugins += @{ Name = "PixieBridge"; Enabled = $true } }
    @{ FileVersion = 3; EngineAssociation = $version; Description = "PixieBridge tests"; Plugins = $plugins } |
        ConvertTo-Json -Depth 5 | Set-Content -Encoding ASCII (Join-Path $Dir "$(Split-Path $Dir -Leaf).uproject")
}

if ($Dev) {
    # Source plugin linked into a dev project and built incrementally (seconds after the first build).
    $project = Join-Path $work "PixieDev"
    New-Project $project $true
    $link = Join-Path $project "Plugins\PixieBridge"
    if (-not (Test-Path $link)) {
        New-Item -ItemType Directory -Force (Split-Path $link) | Out-Null
        New-Item -ItemType Junction -Path $link -Target (Join-Path $repo "ue_plugin\PixieBridge") | Out-Null
    }
    $uproject = Join-Path $project "PixieDev.uproject"
    & (Join-Path $EngineDir "Engine\Build\BatchFiles\Build.bat") UnrealEditor Win64 Development "-Project=$uproject" -WaitMutex -NoHotReload
    if ($LASTEXITCODE -ne 0) { throw "Plugin build failed (exit $LASTEXITCODE)" }
    $tests = Join-Path $project "Content\PixieTests"
    if (Test-Path $tests) { Remove-Item -Recurse -Force $tests }
} else {
    if ($Build) { & (Join-Path $here "..\build_plugin.ps1") -EngineDir $EngineDir }
    $plugin = Join-Path $repo "agent\ue_versions\$version\plugin\PixieBridge"
    if (-not $NoPlugin -and -not (Test-Path (Join-Path $plugin "Binaries"))) {
        throw "No built plugin at $plugin. Run with -Build, -Dev, or run ue_plugin\build_plugin.ps1 first."
    }
    $project = Join-Path $work "PixieTest"
    if (Test-Path $project) { Remove-Item -Recurse -Force $project }
    New-Project $project (-not $NoPlugin)
    if (-not $NoPlugin) { Copy-Item -Recurse $plugin (Join-Path $project "Plugins\PixieBridge") }
    $uproject = Join-Path $project "PixieTest.uproject"
}

$results = Join-Path $work "results.json"
$log = Join-Path $work "editor.log"
if (Test-Path $results) { Remove-Item $results }

$env:PIXIE_AGENT_DIR = Join-Path $repo "agent"
$env:PIXIE_TEST_RESULTS = $results
$env:PIXIE_TEST_FILTER = $Filter
$env:PIXIE_TEST_EXPECT_PLUGIN = if ($NoPlugin) { "0" } else { "1" }
$script = Join-Path $here "ue_tests\pixie_bridge_tests.py"
# Never the developer's own agent\config.json: a throw-away one inside .work.
$env:PIXIE_CONFIG_PATH = Join-Path $work "config.json"

Write-Host "UE $version, project $uproject" -ForegroundColor Cyan
$started = Get-Date
if ($Live) {
    # The PythonScript commandlet has no undo buffer, so undo/rollback tests need the full editor
    # (still headless). The editor may crash while quitting; results.json is written before that.
    $script = (Join-Path $here "ue_tests\pixie_live_tests.py") -replace '\\', '/'
    # UE 5.9's MaterialEditingLibrary refuses to compile materials while FApp::CanEverRender() is false (-NullRHI):
    # add -WithRhi on 5.9 (a real renderer, a window opens) to run the material tests.
    $liveArgs = @("`"$uproject`"", "-ExecutePythonScript=`"$script`"", "-unattended", "-nop4", "-nosplash")
    if (-not $WithRhi) { $liveArgs += "-NullRHI" }
    $liveArgs += @("-nosound", "`"-abslog=$log`"")
    $p = Start-Process -FilePath $editor -PassThru -Wait -ArgumentList $liveArgs
} else {
    # Forward slashes: UE's command-line parser reads "\u..." in "-script=...\ue_plugin\..." as an escape.
    $script = $script -replace '\\', '/'
    & $editor $uproject -run=pythonscript "-script=$script" `
        -unattended -nop4 -nosplash -NullRHI -nosound -stdout -FullStdOutLogOutput "-abslog=$log" | Out-Null
}
Write-Host ("Editor finished in {0:N0}s (exit {1})" -f ((Get-Date) - $started).TotalSeconds, $LASTEXITCODE)

if (-not (Test-Path $results)) {
    Write-Host "No results.json: the test script did not run. Last log lines:" -ForegroundColor Red
    Get-Content $log -Tail 60
    exit 100
}
$data = Get-Content $results -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($t in $data.tests) {
    if ($t.ok) { Write-Host ("  PASS  {0} ({1}s)" -f $t.name, $t.seconds) -ForegroundColor Green }
    else { Write-Host ("  FAIL  {0}`n        {1}" -f $t.name, $t.error) -ForegroundColor Red }
}
$failed = @($data.tests | Where-Object { -not $_.ok }).Count
Write-Host ("{0} passed, {1} failed (engine {2})" -f (@($data.tests).Count - $failed), $failed, $data.engine) -ForegroundColor ($(if ($failed) { "Red" } else { "Green" }))
Write-Host "Details: $results"
exit $failed
