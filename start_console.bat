@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -X utf8 -m helium_migrator
if errorlevel 1 pause
