#!/usr/bin/env bash
set -euo pipefail

archivo=${1:?Indica un archivo}
case "$archivo" in
  index.html|*.py) ;;
  *) echo "Selecciona un archivo Python del repositorio." >&2; exit 1 ;;
esac

registro=$(git ls-files --stage -- ":(literal)$archivo")
if [[ "$registro" != "100644 "* && "$registro" != "100755 "* ]] ||
   [[ ! -f "$archivo" || -L "$archivo" || "$archivo" == /* ||
      "$archivo" == ../* || "$archivo" == */../* || "$archivo" =~ [[:cntrl:]] ]]; then
  echo "El archivo debe estar registrado en Git y ser un archivo normal." >&2
  exit 1
fi
