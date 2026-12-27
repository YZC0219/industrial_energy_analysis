@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0..\.."
title EnergyTrace - Decision workspace
echo EnergyTrace demo - close this window or press Ctrl+C to stop.
python -m apps.platform --demo --open %*
if errorlevel 1 pause
