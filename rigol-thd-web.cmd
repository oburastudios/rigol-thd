@echo off
rem Double-click this file to start the web interface and open a browser.
rem The interface is bound to this computer only (127.0.0.1); to reach it
rem from the network, start it with:  rigol-thd.cmd --web 8080 --bind 0.0.0.0
rem
rem   rigol-thd-web.cmd            on port 8080
rem   rigol-thd-web.cmd 9000       on port 9000
setlocal
cd /d "%~dp0"

set "PORT=8080"
if not "%~1"=="" set "PORT=%~1"

rem The server gets a window of its own; closing that window stops it.
start "rigol-thd" cmd /c ""%~dp0rigol-thd.cmd" --web %PORT% --bind 127.0.0.1"

rem Give it a moment to bind the port, then open the browser.
ping -n 4 127.0.0.1 >nul
start "" "http://127.0.0.1:%PORT%/"
