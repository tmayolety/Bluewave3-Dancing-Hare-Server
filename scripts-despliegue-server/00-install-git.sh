#!/usr/bin/env bash
set -euo pipefail

echo "==> Instalando git (si no está instalado)"
sudo apt-get update -qq
sudo apt-get install -y git || true

command -v git >/dev/null 2>&1 || { echo "❌ No se pudo instalar git"; exit 1; }
echo "OK: git disponible"
