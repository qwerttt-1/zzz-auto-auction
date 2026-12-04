@echo off
setlocal
set "auction_python=%~dp0runtime\python.exe"
if not exist "%auction_python%" set "auction_python=python"
"%auction_python%" "%~dp0auction.py" %*
set "auction_exit=%errorlevel%"
if not "%auction_exit%"=="0" pause
exit /b %auction_exit%
