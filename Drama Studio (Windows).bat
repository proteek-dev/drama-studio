@echo off
rem Double-click this on Windows to start Drama Studio.
title Drama Studio
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0studio\start.ps1"
if errorlevel 1 pause
