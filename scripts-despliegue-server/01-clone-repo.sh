#!/usr/bin/env bash
set -euo pipefail

: "${USERNAME:=mirage}"
: "${HOME_DIR:=/home/${USERNAME}}"
: "${REPO_URL:=https://github.com/tmayolety/Bluewave3-Mirage-Server.git}"
: "${REPO_NAME:=Bluewave3-Mirage-Server}"

REPO_DIR="${HOME_DIR}/${REPO_NAME}"

echo "==> Clonando el repositorio Server en ${HOME_DIR}"
cd "${HOME_DIR}"

if [ -d "${REPO_DIR}" ]; then
  echo "Ya existe ${REPO_DIR}. Saliendo para no sobrescribir."
  exit 0
fi

git clone "${REPO_URL}"

echo "==> Contenido del directorio (${HOME_DIR}):"
ls -la "${HOME_DIR}"

echo "OK: repositorio clonado en ${REPO_DIR}"
