#!/bin/bash
# Novela a EPUB — doble clic para iniciar en macOS.
cd "$(dirname "$0")" || exit 1

PYTHON=""
for candidate in python3.15 python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
    PYTHON="$candidate"
    break
  fi
done

if [ -z "$PYTHON" ]; then
  echo "Falta Python 3.10 o superior."
  echo "Instálalo desde https://www.python.org/downloads/ y vuelve a abrir este archivo."
  read -r -n 1 -p "Pulsa una tecla para cerrar..."
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "Preparando la aplicación (solo la primera vez)..."
  "$PYTHON" -m venv .venv || exit 1
fi

if [ ! -f .venv/.instalado ] || [ requirements.txt -nt .venv/.instalado ]; then
  echo "Instalando componentes (solo la primera vez, puede tardar un minuto)..."
  .venv/bin/python -m pip install --quiet --upgrade pip
  .venv/bin/python -m pip install --quiet -r requirements.txt || { read -r -n 1 -p "No se pudo instalar. Pulsa una tecla para cerrar..."; exit 1; }
  touch .venv/.instalado
fi

exec .venv/bin/python server.py
