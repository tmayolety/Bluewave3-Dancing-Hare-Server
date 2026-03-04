#!/bin/bash
# Copia el código del repo a /opt/alarms-history y reinicia el servicio.
# Ejecutar desde el directorio del repo después de 'git pull':
#   sudo ./update_to_opt.sh
# El servicio alarms-history usa SIEMPRE /opt/alarms-history; sin este paso
# los cambios no se aplican.

set -e

INSTALL_DIR="/opt/alarms-history"
SERVICE_USER="alarms"

if [ "$EUID" -ne 0 ]; then
    echo "Ejecuta con sudo: sudo $0"
    exit 1
fi

if [ ! -d "$INSTALL_DIR" ]; then
    echo "No existe $INSTALL_DIR. Ejecuta primero: sudo ./install_ubuntu.sh"
    exit 1
fi

if [ ! -f "alarm_monitor.py" ] || [ ! -f "plc_bridge.py" ]; then
    echo "Ejecuta este script desde el directorio del repo (Bluewave3-Mirage-Server)."
    exit 1
fi

echo "Actualizando código en $INSTALL_DIR..."
cp -v *.py "$INSTALL_DIR/"
cp requirements.txt "$INSTALL_DIR/" 2>/dev/null || true
for f in alarms.json signals.json events.json; do
    [ -f "$f" ] && cp -v "$f" "$INSTALL_DIR/" 2>/dev/null || true
done
chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"

echo "Reiniciando alarms-history..."
systemctl restart alarms-history

echo "Listo. Ver logs: sudo journalctl -u alarms-history -f"
