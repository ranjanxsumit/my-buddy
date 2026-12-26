@echo off
if not exist "%~dp0.venv311\Scripts\pythonw.exe" (
  echo My Buddy is not installed yet. Follow the install steps in README.md.
  pause
  exit /b 1
)
start "" /D "%~dp0." "%~dp0.venv311\Scripts\pythonw.exe" -m my_buddy
