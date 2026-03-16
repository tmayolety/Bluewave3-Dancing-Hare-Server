#!/bin/bash
# Copia el código del repo a /opt/alarms-history, actualiza dependencias Python
# y reinicia el servicio. Ejecutar desde el directorio del repo después de 'git pull':
#   sudo ./update_to_opt.sh
# Necesario para que cambios de código Y de requirements.txt (ej. migración OPC UA → Modbus) se apliquen.

set -e

INSTALL_DIR="/opt/alarms-history"
SERVICE_USER="alarms"

if [ "$EUID" -ne 0 ]; then
    echo "Ejecuta con sudo: sudo $0"
    exit 1
fi

if [ ! -d "$INSTALL_DIR" ]; then
    echo "No existe $INSTALL_DIR. Ejecuta primero los scripts de instalación (04-server-install.sh)."
    exit 1
fi

if [ ! -f "alarm_monitor.py" ] || [ ! -f "plc_bridge.py" ]; then
    echo "Ejecuta este script desde el directorio del repo (Bluewave3-Mirage-Server)."
    exit 1
fi

echo "==> Copiando código a $INSTALL_DIR..."
cp -v *.py "$INSTALL_DIR/"
cp requirements.txt "$INSTALL_DIR/" 2>/dev/null || true
for f in *.json; do
    [ -f "$f" ] && cp -v "$f" "$INSTALL_DIR/" 2>/dev/null || true
done
chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"

echo "==> Actualizando dependencias Python (venv)..."
if [ -x "$INSTALL_DIR/venv/bin/pip" ]; then
    sudo -u "$SERVICE_USER" "$INSTALL_DIR/venv/bin/pip" install --quiet -r "$INSTALL_DIR/requirements.txt"
    echo "    Dependencias actualizadas."
else
    echo "    AVISO: no hay venv en $INSTALL_DIR/venv; no se actualizan dependencias."
fi

echo "==> Reiniciando alarms-history..."
systemctl restart alarms-history

echo ""
echo "Listo. Ver logs: sudo journalctl -u alarms-history -f"
echo "Si pasaste de OPC UA a Modbus, revisa /etc/alarms-history.env: PLC_IP, PLC_PORT=502 (o MODBUS_PLC_PORT=502)."
