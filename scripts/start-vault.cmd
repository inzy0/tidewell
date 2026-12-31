@echo off
rem Start the Tidewell vault on this computer (http://127.0.0.1:8780).
rem Settings come from ..\.env. The log goes to %USERPROFILE%\.tier1-vault\vault.log.
setlocal
cd /d "%~dp0.."
rem already running? then there is nothing to do
curl.exe -s -m 2 http://127.0.0.1:8780/api/health 2>nul | findstr /c:"tier1" >nul && exit /b 0
if not exist "%USERPROFILE%\.tier1-vault" mkdir "%USERPROFILE%\.tier1-vault"
".venv\Scripts\python.exe" -m tier1 >> "%USERPROFILE%\.tier1-vault\vault.log" 2>&1
