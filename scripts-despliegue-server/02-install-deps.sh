#!/usr/bin/env bash
set -euo pipefail

echo "==> Actualizando sistema e instalando dependencias para el Server"
sudo apt-get update -y
sudo apt-get install -y python3 python3-pip python3-venv

echo "OK: dependencias base instaladas"
