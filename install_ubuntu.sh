#!/bin/bash
# Script de instalación para Ubuntu
# Instala el servidor de datos históricos en un sistema Ubuntu

set -e  # Salir si hay algún error

echo "🚀 === INSTALACIÓN SERVIDOR DE DATOS HISTÓRICOS ==="
echo ""

# Colores para output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Verificar que se ejecuta como root o con sudo
if [ "$EUID" -ne 0 ]; then 
    echo -e "${YELLOW}⚠️  Este script requiere privilegios de administrador${NC}"
    echo "   Ejecuta: sudo $0"
    exit 1
fi

# Directorio de instalación
INSTALL_DIR="/opt/alarms-history"
SERVICE_USER="alarms"

echo "📦 Paso 1: Actualizando sistema..."
apt-get update -qq

echo "📦 Paso 2: Instalando dependencias del sistema..."
apt-get install -y python3 python3-pip python3-venv git

echo "📦 Paso 3: Creando usuario de servicio..."
if ! id "$SERVICE_USER" &>/dev/null; then
    useradd -r -s /bin/false -d "$INSTALL_DIR" "$SERVICE_USER"
    echo -e "${GREEN}✅ Usuario $SERVICE_USER creado${NC}"
else
    echo -e "${YELLOW}⚠️  Usuario $SERVICE_USER ya existe${NC}"
fi

echo "📦 Paso 4: Creando directorio de instalación..."
mkdir -p "$INSTALL_DIR"
chown "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"

echo "📦 Paso 5: Copiando archivos..."
# Nota: Este script asume que los archivos están en el directorio actual
# Si se ejecuta desde otro lugar, ajustar las rutas

if [ ! -f "requirements.txt" ]; then
    echo -e "${RED}❌ Error: No se encuentra requirements.txt${NC}"
    echo "   Asegúrate de ejecutar este script desde el directorio del proyecto"
    exit 1
fi

# Copiar archivos necesarios
cp *.py "$INSTALL_DIR/"
cp *.sh "$INSTALL_DIR/" 2>/dev/null || true
cp requirements.txt "$INSTALL_DIR/"
cp alarms.json "$INSTALL_DIR/" 2>/dev/null || echo -e "${YELLOW}⚠️  alarms.json no encontrado (se puede copiar después)${NC}"
cp signals.json "$INSTALL_DIR/" 2>/dev/null || echo -e "${YELLOW}⚠️  signals.json no encontrado (se puede copiar después)${NC}"

chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"

echo "📦 Paso 6: Creando entorno virtual Python..."
cd "$INSTALL_DIR"
sudo -u "$SERVICE_USER" python3 -m venv venv

echo "📦 Paso 7: Instalando dependencias Python..."
sudo -u "$SERVICE_USER" "$INSTALL_DIR/venv/bin/pip" install --upgrade pip
sudo -u "$SERVICE_USER" "$INSTALL_DIR/venv/bin/pip" install -r requirements.txt

echo "📦 Paso 8: Importando alarmas iniciales..."
if [ -f "$INSTALL_DIR/alarms.json" ]; then
    sudo -u "$SERVICE_USER" "$INSTALL_DIR/venv/bin/python" "$INSTALL_DIR/import_alarms.py"
    echo -e "${GREEN}✅ Alarmas importadas${NC}"
else
    echo -e "${YELLOW}⚠️  alarms.json no encontrado. Importa las alarmas manualmente después:${NC}"
    echo "   cd $INSTALL_DIR"
    echo "   sudo -u $SERVICE_USER venv/bin/python import_alarms.py"
fi

echo "📦 Paso 8.1: Importando señales analógicas iniciales..."
if [ -f "$INSTALL_DIR/signals.json" ]; then
    sudo -u "$SERVICE_USER" "$INSTALL_DIR/venv/bin/python" "$INSTALL_DIR/import_signals.py"
    echo -e "${GREEN}✅ Señales analógicas importadas${NC}"
else
    echo -e "${YELLOW}⚠️  signals.json no encontrado. Importa las señales manualmente después:${NC}"
    echo "   cd $INSTALL_DIR"
    echo "   sudo -u $SERVICE_USER venv/bin/python import_signals.py"
fi

echo "📦 Paso 9: Creando servicio systemd..."
cat > /etc/systemd/system/alarms-history.service <<EOF
[Unit]
Description=Alarms History Server
After=network.target

[Service]
Type=simple
User=$SERVICE_USER
WorkingDirectory=$INSTALL_DIR
Environment="PATH=$INSTALL_DIR/venv/bin"
ExecStart=$INSTALL_DIR/venv/bin/python $INSTALL_DIR/start_server.py
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

echo "📦 Paso 10: Recargando systemd..."
systemctl daemon-reload

echo ""
echo -e "${GREEN}✅ Instalación completada${NC}"
echo ""
echo "📝 Próximos pasos:"
echo ""
echo "1. Configurar conexión al PLC:"
echo "   Edita: $INSTALL_DIR/config.py"
echo "   O configura variables de entorno en /etc/systemd/system/alarms-history.service"
echo ""
echo "2. Iniciar el servicio:"
echo "   sudo systemctl start alarms-history"
echo ""
echo "3. Habilitar inicio automático:"
echo "   sudo systemctl enable alarms-history"
echo ""
echo "4. Ver logs:"
echo "   sudo journalctl -u alarms-history -f"
echo ""
echo "5. Verificar estado:"
echo "   sudo systemctl status alarms-history"
echo ""
