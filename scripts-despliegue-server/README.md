# Bluewave3 Mirage Server — Scripts de instalación

Scripts para desplegar el **Server** (datos históricos + puente OPC UA) en el PC industrial (Ubuntu).  
Carpeta independiente de los repos Display y Server.

> Variables:
> ```bash
> export USERNAME=mirage
> export REPO_URL="https://github.com/tmayolety/Bluewave3-Mirage-Server.git"
> export REPO_NAME="Bluewave3-Mirage-Server"
> ```

## Orden de ejecución

```bash
./00-install-git.sh
./01-clone-repo.sh
./02-install-deps.sh
./03-ssh-enable.sh

./04-server-install.sh
./05-import-catalogs.sh
./06-systemd-service.sh
./07-setup-env.sh
./08-enable-start.sh
```

Luego:

- **API:** http://localhost:8000 (o la IP del PC)
- **WebSocket puente (paneles):** ws://IP_PC:8765
- **Logs:** `sudo journalctl -u alarms-history -f`

## Modo puente (Mirage)

En `07-setup-env.sh` se pregunta si usar **modo puente** (recomendado). Si eliges sí:

- El Server es el único cliente OPC UA al PLC.
- Los paneles Display se conectan a este Server por WebSocket (puerto 8765).
- Debes indicar los paneles en formato: `IP:watchdog_index:nombre`  
  Ejemplo: `192.168.10.200:3:HMI M.S.B.,192.168.10.206:4:HMI Bridge PC`

Por defecto el Server usa el path OPC UA de Mirage (Application.OPC_UA, 750-8213 2ETH CAN). Si tu PLC es otro, edita `/etc/alarms-history.env` y define `OPCUA_GLOBALVARS_BASE_PATH` (y si aplica `OPCUA_ALARMS_BASE_PATH`, `OPCUA_EVENTS_BASE_PATH`).

## Actualizar un despliegue ya existente

Desde la carpeta de scripts (con el repo ya clonado):

```bash
export USERNAME=mirage
cd /home/mirage/Bluewave3-Mirage-Server
git pull
cd /ruta/a/scripts-despliegue-server
sudo ./04-server-install.sh
sudo systemctl restart alarms-history
```

O desde el propio repo (recomendado): usar `update_to_opt.sh` del repo Server:

```bash
cd /home/mirage/Bluewave3-Mirage-Server
git pull
sudo ./update_to_opt.sh
```

(O ejecutar 04 pasando `REPO_DIR` si el repo está en otra ruta.)
