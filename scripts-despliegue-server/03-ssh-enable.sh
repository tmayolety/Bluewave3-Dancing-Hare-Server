#!/usr/bin/env bash
set -euo pipefail

echo "==> Habilitando SSH (opcional)"
sudo apt-get install -y openssh-server || true
sudo systemctl enable ssh 2>/dev/null || sudo systemctl enable sshd 2>/dev/null || true
sudo systemctl start ssh 2>/dev/null || sudo systemctl start sshd 2>/dev/null || true

echo "OK: SSH habilitado (o ya estaba)"
