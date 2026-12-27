@echo off
cd /d "%~dp0..\.."
title Industrial Energy Diagnostics
echo Starting workbench: http://127.0.0.1:8010/diagnostics
echo Keep this window open while using the workbench.
if not exist "%CD%\tmp\diagnostics_runtime" mkdir "%CD%\tmp\diagnostics_runtime"
set "TEMP=%CD%\tmp\diagnostics_runtime"
set "TMP=%TEMP%"
python -m tools.start_diagnostics --mode auto --port 8010
pause
