param(
    [Parameter(Mandatory=$true)][string]$Engine,
    [Parameter(Mandatory=$true)][string]$Glb
)
$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot '..'
$editor = Join-Path $Engine 'Engine/Binaries/Win64/UnrealEditor-Cmd.exe'
if (!(Test-Path -LiteralPath $editor)) { throw "Editor missing at $editor" }
$env:PIXIE_TEST_GLB = (Resolve-Path -LiteralPath $Glb).Path
$env:PIXIE_TEST_ROOT = Join-Path $root ("reports/UE_" + [guid]::NewGuid().ToString('N'))
$env:PYTHONPATH = Join-Path $root 'agent'
Push-Location $root
try {
    python tools/check_local_import.py
    if ($LASTEXITCODE) { throw 'Fixture failed' }
    $test = $env:PIXIE_TEST_ROOT
    New-Item -ItemType Directory "$test/Config","$test/DDC" | Out-Null
    "[DerivedDataCacheGraphs]`nPixieTest=(Local)`n[PixieTest]`nRoot=(Type=KeyLength,Length=120,Inner=AsyncPut)`nAsyncPut=(Type=AsyncPut,Inner=Local)`nLocal=(Type=FileSystem,Path=%GAMEDIR%DDC)" | Set-Content "$test/Config/DefaultEngine.ini"
    & $editor "$test/UETest.uproject" "-ExecutePythonScript=$test/check.py" -ddc=PixieTest "-LocalDataCachePath=$test/DDC" -DDC-ForceMemoryCache -RenderOffscreen -dx11 -corelimit=4 -unattended -nosound -nop4 -NoSplash -stdout
    if ($LASTEXITCODE -or !(Select-String -Quiet -SimpleMatch PIXIE_LOCAL_IMPORT_OK "$test/Saved/Logs/UETest.log")) {
        throw "Check $test/Saved/Logs/UETest.log"
    }
} finally {
    Pop-Location
}
