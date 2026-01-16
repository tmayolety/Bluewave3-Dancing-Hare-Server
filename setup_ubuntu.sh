#!/bin/bash
# Script rápido de configuración para Ubuntu
# Configura variables de entorno y ajusta el servicio

set -e

echo "⚙️  === CONFIGURACIÓN RÁPIDA UBUNTU ==="
echo ""

# Colores
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

INSTALL_DIR="/opt/alarms-history"
SERVICE_FILE="/etc/systemd/system/alarms-history.service"

if [ ! -f "$SERVICE_FILE" ]; then
    echo "❌ Servicio no encontrado. Ejecuta primero: sudo ./install_ubuntu.sh"
    exit 1
fi

echo "📝 Configuración del PLC:"
read -p "   IP del PLC [192.168.11.11]: " PLC_IP
PLC_IP=${PLC_IP:-192.168.11.11}

read -p "   Puerto OPC UA [4840]: " PLC_PORT
PLC_PORT=${PLC_PORT:-4840}

read -p "   Usuario OPC UA [admin]: " PLC_USERNAME
PLC_USERNAME=${PLC_USERNAME:-admin}

read -sp "   Contraseña OPC UA [wago]: " PLC_PASSWORD
PLC_PASSWORD=${PLC_PASSWORD:-wago}
echo ""

read -p "   Intervalo de lectura en segundos [0.5]: " POLL_INTERVAL
POLL_INTERVAL=${POLL_INTERVAL:-0.5}

read -p "   Intervalo analógicas (segundos) [60]: " ANALOG_POLL_INTERVAL_SEC
ANALOG_POLL_INTERVAL_SEC=${ANALOG_POLL_INTERVAL_SEC:-60}

read -p "   Puerto de la API [8000]: " API_PORT
API_PORT=${API_PORT:-8000}

echo ""
echo "📝 Actualizando configuración..."

# Crear archivo de entorno para el servicio
ENV_FILE="/etc/alarms-history.env"
cat > "$ENV_FILE" <<EOF
PLC_IP=$PLC_IP
PLC_PORT=$PLC_PORT
PLC_USERNAME=$PLC_USERNAME
PLC_PASSWORD=$PLC_PASSWORD
POLL_INTERVAL=$POLL_INTERVAL
ANALOG_POLL_INTERVAL_SEC=$ANALOG_POLL_INTERVAL_SEC
API_PORT=$API_PORT
DATABASE_PATH=$INSTALL_DIR/alarms_history.db
EOF

chmod 600 "$ENV_FILE"

# Actualizar servicio para usar variables de entorno
sed -i '/\[Service\]/a EnvironmentFile=/etc/alarms-history.env' "$SERVICE_FILE"

echo -e "${GREEN}✅ Configuración guardada en $ENV_FILE${NC}"
echo ""
echo "📝 Reiniciando servicio..."
systemctl daemon-reload
systemctl restart alarms-history

echo ""
echo -e "${GREEN}✅ Configuración completada${NC}"
echo ""
echo "📊 Verificar estado:"
echo "   sudo systemctl status alarms-history"
echo ""
echo "📋 Ver logs:"
echo "   sudo journalctl -u alarms-history -f"
echo ""
