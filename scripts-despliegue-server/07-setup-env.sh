#!/usr/bin/env bash
set -euo pipefail

: "${INSTALL_DIR:=/opt/alarms-history}"

ENV_FILE="/etc/alarms-history.env"
SERVICE_FILE="/etc/systemd/system/alarms-history.service"

if [ ! -f "$SERVICE_FILE" ]; then
  echo "❌ Servicio no encontrado. Ejecuta antes: ./06-systemd-service.sh"
  exit 1
fi

echo "📝 Configuración del PLC y modo puente"
read -p "   IP del PLC [192.168.11.11]: " PLC_IP
PLC_IP=${PLC_IP:-192.168.11.11}

read -p "   Puerto OPC UA [4840]: " PLC_PORT
PLC_PORT=${PLC_PORT:-4840}

read -p "   Usuario OPC UA [admin]: " PLC_USERNAME
PLC_USERNAME=${PLC_USERNAME:-admin}

read -sp "   Contraseña OPC UA [wago]: " PLC_PASSWORD
PLC_PASSWORD=${PLC_PASSWORD:-wago}
echo ""

read -p "   Intervalo de lectura (s) [0.5]: " POLL_INTERVAL
POLL_INTERVAL=${POLL_INTERVAL:-0.5}

read -p "   Puerto API [8000]: " API_PORT
API_PORT=${API_PORT:-8000}

echo ""
read -p "   ¿Usar modo PUENTE? (paneles conectan aquí, una sola conexión PLC) [S/n]: " USE_BRIDGE_ANSWER
USE_BRIDGE_ANSWER=${USE_BRIDGE_ANSWER:-s}
if echo "$USE_BRIDGE_ANSWER" | grep -qi "^s"; then
  USE_BRIDGE="1"
  echo "   Paneles: IP:watchdog_index:nombre (ej. 192.168.11.24:4:HMI Engine Room,192.168.11.25:5:HMI Bridge)"
  read -p "   BRIDGE_STATIONS: " BRIDGE_STATIONS
  BRIDGE_STATIONS=${BRIDGE_STATIONS:-"192.168.11.24:4:HMI Engine Room,192.168.11.25:5:HMI Bridge"}
else
  USE_BRIDGE="0"
  BRIDGE_STATIONS=""
fi

echo ""
echo "📝 Escribiendo ${ENV_FILE}"

sudo tee "$ENV_FILE" >/dev/null <<EOF
PLC_IP=$PLC_IP
PLC_PORT=$PLC_PORT
PLC_USERNAME=$PLC_USERNAME
PLC_PASSWORD=$PLC_PASSWORD
POLL_INTERVAL=$POLL_INTERVAL
API_PORT=$API_PORT
DATABASE_PATH=$INSTALL_DIR/alarms_history.db
USE_BRIDGE=$USE_BRIDGE
BRIDGE_STATIONS="$BRIDGE_STATIONS"
EOF

sudo chmod 600 "$ENV_FILE"

# Asegurar que el servicio use el env (evitar duplicados)
if ! grep -q 'EnvironmentFile=' "$SERVICE_FILE"; then
  sudo sed -i '/\[Service\]/a EnvironmentFile=-/etc/alarms-history.env' "$SERVICE_FILE"
fi

sudo systemctl daemon-reload
sudo systemctl restart alarms-history 2>/dev/null || true

echo ""
echo "✅ Configuración guardada. Por defecto Mirage usa Application.OPC_UA (750-8213 2ETH CAN). Si es otro PLC, edita $ENV_FILE y define OPCUA_GLOBALVARS_BASE_PATH."
echo ""
echo "Ver estado: sudo systemctl status alarms-history"
echo "Ver logs:   sudo journalctl -u alarms-history -f"
