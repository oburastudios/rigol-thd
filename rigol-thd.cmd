@echo off
rem Run rigol-thd on Windows from an unpacked copy, without installing it.
rem
rem   rigol-thd.cmd --demo clean            one measurement on bundled data
rem   rigol-thd.cmd --web 8080              the web interface
rem   rigol-thd.cmd --gui                   the desktop window
rem   rigol-thd.cmd --scope 192.168.1.50    a real oscilloscope
rem
rem Needs Python 3.9 or newer with numpy.  Install both with:
rem   py -3 -m pip install numpy
setlocal
cd /d "%~dp0"

set "PY="
where py.exe >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python.exe >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo Python 3.9 or newer was not found on this computer.
  echo Install it from https://www.python.org/downloads/windows/
  echo ^(tick "Add python.exe to PATH"^), then run this file again.
  exit /b 9009
)

%PY% -m rigol_thd %*
exit /b %errorlevel%
