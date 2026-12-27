@echo off
chcp 65001 >nul
cd /d "%~dp0..\.."
title Industrial Energy - Visualization
echo Starting EnergyTrace visualization service: report, dashboard, diagnostics, pipeline, data explorer
echo Keep this window open while using it; closing it stops the service.
powershell -NoProfile -ExecutionPolicy Bypass -File "%CD%\tools\start_viz.ps1"
if errorlevel 1 pause
