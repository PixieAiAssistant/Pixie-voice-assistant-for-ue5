# 1. Remove old builds
Remove-Item -Path "dist", "build", "*.spec" -Recurse -Force -ErrorAction SilentlyContinue

# 2. Run PyInstaller with hidden imports and resources
pyinstaller --noconfirm --onedir --windowed --name Pixie `
  --icon=icon.ico `
  --collect-all google.genai `
  --collect-all customtkinter `
  --collect-all cryptography `
  --collect-all pyaudio `
  --collect-data pyaudio `
  --hidden-import=customtkinter `
  --hidden-import=onboarding `
  --hidden-import=app_shell `
  --hidden-import=ui_theme `
  --hidden-import=presets `
  --hidden-import=config_loader `
  --hidden-import=licensing `
  --hidden-import=ue_tools `
  --hidden-import=ue_blueprint_tools `
  --hidden-import=ue_bp_templates `
  --hidden-import=claude_agent `
  --hidden-import=claude_setup `
  --hidden-import=claude_tools `
  --hidden-import=openrouter_agent `
  --hidden-import=openrouter_setup `
  --hidden-import=cli_setup `
  --hidden-import=opencode_setup `
  --hidden-import=job_manager `
  --hidden-import=resource_locks `
  --hidden-import=tool_router `
  --hidden-import=pixie_mcp_http `
  --hidden-import=content_tools `
  --hidden-import=unreal_mcp `
  --hidden-import=cli_brains `
  --hidden-import=action_journal `
  --hidden-import=ue_undo `
  --hidden-import=ue_python_guard `
  --hidden-import=ue_material_tools `
  --hidden-import=ue_input_tools `
  --hidden-import=gdd `
  --hidden-import=win_apps `
  --hidden-import=ue_versions `
  --hidden-import=audio_control `
  --hidden-import=hotkeys `
  --hidden-import=control_pill `
  --hidden-import=brain_console `
  --hidden-import=ue_bridge `
  --hidden-import=ue58_core `
  --hidden-import=plugin_builder `
  --hidden-import=ue_script_library `
  --hidden-import=remote_execution `
  --hidden-import=pyaudio `
  --hidden-import=_portaudio `
  --hidden-import=mss `
  --hidden-import=pyperclip `
  --hidden-import=PIL `
  --hidden-import=PIL._imagingtk `
  --hidden-import=pypdf `
  --hidden-import=cryptography `
  --hidden-import=google.genai `
  --hidden-import=winreg `
  --add-data "presets.py;." `
  --add-data "icon.ico;." `
  main.py

# 3. Check the result
$exePath = "dist\Pixie\Pixie.exe"
if (Test-Path $exePath) {
    Write-Host "========================================" -ForegroundColor Green
    Write-Host "SUCCESS: Pixie.exe was built!" -ForegroundColor Green
    Write-Host "Path: $exePath" -ForegroundColor Green
    Write-Host "========================================" -ForegroundColor Green
} else {
    Write-Host "ERROR: Pixie.exe not found in dist/Pixie!" -ForegroundColor Red
}