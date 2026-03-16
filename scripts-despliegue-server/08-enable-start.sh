#!/usr/bin/env bash
set -euo pipefail

echo "==> Habilitando e iniciando alarms-history"
sudo systemctl daemon-reload
sudo systemctl enable --now alarms-history.service

echo ""
echo "==> Estado del servicio:"
systemctl --no-pager status alarms-history.service || true

echo ""
echo "   API:        http://$(hostname -I | awk '{print $1}'):8000"
echo "   WebSocket:  ws://$(hostname -I | awk '{print $1}'):8765 (modo puente)"
echo "   Logs:       sudo journalctl -u alarms-history -f"
echo "OK: Server en marcha"
