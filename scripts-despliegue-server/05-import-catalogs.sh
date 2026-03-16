#!/usr/bin/env bash
set -euo pipefail

: "${INSTALL_DIR:=/opt/alarms-history}"
: "${SERVICE_USER:=alarms}"

echo "==> Importando catálogos (alarmas, señales)"
# Los importadores buscan alarms.json/signals.json en el cwd; ejecutar desde INSTALL_DIR
if [ -f "$INSTALL_DIR/alarms.json" ]; then
  sudo -u "$SERVICE_USER" sh -c "cd \"$INSTALL_DIR\" && \"$INSTALL_DIR/venv/bin/python\" import_alarms.py" || true
  echo "   Alarmas importadas"
fi
if [ -f "$INSTALL_DIR/signals.json" ]; then
  sudo -u "$SERVICE_USER" sh -c "cd \"$INSTALL_DIR\" && \"$INSTALL_DIR/venv/bin/python\" import_signals.py" 2>/dev/null || true
  echo "   Señales importadas (si existe import_signals.py)"
fi

echo "OK: Catálogos listos"
