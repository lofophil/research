@echo off
if not exist "%~dp006_AI_Paper\app\AI_Paper.exe" (
  echo The window program is not part of the repository. Use the command line: 06_AI_Paper\GETTING_STARTED.md
  pause
  exit /b 1
)
start "" "%~dp006_AI_Paper\app\AI_Paper.exe"
