#!/usr/bin/env bash
set -euo pipefail

: "${INSTALL_DIR:=/opt/alarms-history}"
: "${SERVICE_USER:=alarms}"

echo "==> Creando servicio systemd: alarms-history.service"

sudo tee /etc/systemd/system/alarms-history.service >/dev/null <<SERVICE
[Unit]
Description=Bluewave3 Mirage Server (datos históricos + puente OPC UA)
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${INSTALL_DIR}
Environment=PYTHONUNBUFFERED=1
Environment=PATH=${INSTALL_DIR}/venv/bin
EnvironmentFile=-/etc/alarms-history.env
ExecStart=${INSTALL_DIR}/venv/bin/python ${INSTALL_DIR}/start_server.py
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
SERVICE

sudo systemctl daemon-reload
echo "OK: Servicio alarms-history creado (configuración en 07-setup-env.sh)"
