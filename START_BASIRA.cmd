@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -I -B -X utf8 runtime/app/launch.py serve --open
