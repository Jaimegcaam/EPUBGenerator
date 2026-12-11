@echo off
setlocal
cd /d "%~dp0"
title Novela a EPUB

:: Novela a EPUB - doble clic para iniciar en Windows.
set "PYTHON="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PYTHON=py -3"
if not defined PYTHON (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
    if not errorlevel 1 set "PYTHON=python"
)
if not defined PYTHON (
    echo Falta Python 3.10 o superior.
    echo Instalalo desde https://www.python.org/downloads/ ^(marca "Add python.exe to PATH"^) y vuelve a abrir este archivo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Preparando la aplicacion ^(solo la primera vez^)...
    %PYTHON% -m venv .venv
    if errorlevel 1 ( pause & exit /b 1 )
)

if not exist ".venv\.instalado" (
    echo Instalando componentes ^(solo la primera vez, puede tardar un minuto^)...
    ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
    ".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
    if errorlevel 1 ( echo No se pudo instalar. & pause & exit /b 1 )
    echo ok > ".venv\.instalado"
)

".venv\Scripts\python.exe" server.py
pause
