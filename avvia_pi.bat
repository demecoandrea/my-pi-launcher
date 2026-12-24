@echo off
rem ===================================================================
rem  my-pi-launcher: usa Pi con un modello locale (llama.cpp)
rem    avvia_pi.bat              apre il launcher
rem    avvia_pi.bat -log         log del server llama.cpp in diretta
rem    avvia_pi.bat -ferma       ferma il server llama.cpp del launcher
rem  Si puo' anche trascinare una cartella sopra questo file.
rem ===================================================================
setlocal
cd /d "%~dp0"

rem Python 3.11 o piu' recente, con tkinter. "py" e' il suo launcher ufficiale.
set "PY="
where py >nul 2>nul && py -3 -c "import sys,tkinter; sys.exit(sys.version_info < (3,11))" >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && python -c "import sys,tkinter; sys.exit(sys.version_info < (3,11))" >nul 2>nul && set "PY=python"
if not defined PY (
    echo Serve Python 3.11 o piu' recente. Per installarlo:
    echo     winget install -e --id Python.Python.3.13
    echo Poi riapri avvia_pi.bat.
    pause
    exit /b 1
)

if /i "%~1"=="-log" goto console
if /i "%~1"=="-ferma" goto console

rem Percorso esatto di pythonw.exe: apre la finestra senza una console dietro
for /f "delims=" %%P in ('%PY% -c "import sys,pathlib; print(pathlib.Path(sys.executable).with_name('pythonw.exe'))"') do set "PYW=%%P"
start "" "%PYW%" -E -s "%~dp0launcher\avvia.py" %*
exit /b 0

:console
%PY% -E -s "%~dp0launcher\avvia.py" %*
if errorlevel 1 pause
