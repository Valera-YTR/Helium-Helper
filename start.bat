@echo off
chcp 65001 >nul
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw -X utf8 "%~dp0app.pyw"
    exit /b 0
)
where pyw >nul 2>nul
if %errorlevel%==0 (
    start "" pyw -3 -X utf8 "%~dp0app.pyw"
    exit /b 0
)
echo Не найден pythonw.exe. Установите Python 3.13 или запустите вручную: python app.pyw
pause
