#!/usr/bin/env bash
set -euo pipefail

: "${USERNAME:=mirage}"
: "${HOME_DIR:=/home/${USERNAME}}"
: "${REPO_NAME:=Bluewave3-Mirage-Server}"
: "${INSTALL_DIR:=/opt/alarms-history}"
: "${SERVICE_USER:=alarms}"

REPO_DIR="${HOME_DIR}/${REPO_NAME}"

if [ ! -d "${REPO_DIR}" ]; then
  echo "❌ No existe ${REPO_DIR}. Ejecuta antes: ./01-clone-repo.sh"
  exit 1
fi

echo "==> Creando usuario de servicio (${SERVICE_USER})..."
if ! id "$SERVICE_USER" &>/dev/null; then
  sudo useradd -r -s /bin/false -d "$INSTALL_DIR" "$SERVICE_USER"
  echo "OK: Usuario $SERVICE_USER creado"
else
  echo "   Usuario $SERVICE_USER ya existe"
fi

echo "==> Creando directorio de instalación ${INSTALL_DIR}"
sudo mkdir -p "$INSTALL_DIR"
sudo chown "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"

echo "==> Copiando archivos desde ${REPO_DIR}"
sudo cp -f "${REPO_DIR}"/*.py "$INSTALL_DIR/" 2>/dev/null || true
sudo cp -f "${REPO_DIR}"/requirements.txt "$INSTALL_DIR/" 2>/dev/null || true
for f in alarms.json signals.json events.json; do
  [ -f "${REPO_DIR}/${f}" ] && sudo cp -f "${REPO_DIR}/${f}" "$INSTALL_DIR/" || true
done
sudo chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"

echo "==> Creando venv e instalando dependencias Python"
cd "$INSTALL_DIR"
sudo -u "$SERVICE_USER" python3 -m venv venv
sudo -u "$SERVICE_USER" "$INSTALL_DIR/venv/bin/pip" install --upgrade pip
sudo -u "$SERVICE_USER" "$INSTALL_DIR/venv/bin/pip" install -r requirements.txt

echo "OK: Server instalado en ${INSTALL_DIR}"
