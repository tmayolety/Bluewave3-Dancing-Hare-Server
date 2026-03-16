# Guía de Despliegue - Servidor de Datos Históricos

> **Importante:** El servicio `alarms-history` **siempre** ejecuta el código en `/opt/alarms-history/`, no el del repo. Después de cada **`git pull`** debes copiar el código a `/opt` y reiniciar; si no, los cambios no se aplican.
>
> ```bash
> cd ~/Bluewave3-Mirage-Server
> git pull
> sudo ./update_to_opt.sh
> ```
>
> Si no tienes `update_to_opt.sh`: `sudo cp *.py /opt/alarms-history/` y `sudo systemctl restart alarms-history`.

**Rendimiento y diagnóstico del puente:** ver [BRIDGE_PERFORMANCE.md](BRIDGE_PERFORMANCE.md).

## Arquitectura del Sistema

```
┌─────────────────────────────────────────────────────────────┐
│                    PC INDUSTRIAL (Ubuntu)                    │
│  (Servidor donde se ejecuta el Historical Server)           │
│                                                              │
│  ┌──────────────────────┐                                   │
│  │  Historical Server   │                                   │
│  │  (Este proyecto)     │                                   │
│  │                      │                                   │
│  │  - OPC UA Client ────┼──────────────────┐               │
│  │  - Monitor          │                  │               │
│  │  - API REST         │                  │               │
│  │  - Database         │                  │               │
│  └──────────────────────┘                  │               │
│                                            │               │
│                                    ┌───────▼───────┐      │
│                                    │     PLC       │      │
│                                    │  (192.168.x.x)│      │
│                                    │  OPC UA :4840 │      │
│                                    └───────────────┘      │
└─────────────────────────────────────────────────────────────┘

NOTA: En modo sin puente (USE_BRIDGE=0), el Historical Server se conecta
      directamente al PLC vía OPC UA. En modo puente (USE_BRIDGE=1, Mirage),
      el Server es el único cliente OPC UA al PLC; el historiador recibe
      datos del puente en el mismo proceso. No necesita el AMS Server.

┌─────────────────────────────────────────────────────────────┐
│              PC DE DESARROLLO                               │
│  (Tu PC actual - solo para desarrollo)                      │
│                                                              │
│  - Código fuente                                            │
│  - Git repository                                           │
│  - Testing                                                  │
└─────────────────────────────────────────────────────────────┘
```

## Pasos de Despliegue

### 1. En tu PC de Desarrollo (Actual)

**Preparar el código para producción:**

```bash
# 1. Asegúrate de que todo funciona localmente
py -m pip install -r requirements.txt
py import_alarms.py
py start_server.py  # Para probar (necesitarás acceso al PLC o simular)

# 2. Verificar que no hay errores
py -m py_compile *.py

# 3. Preparar para transferir al PC industrial
# Opción A: Usar Git (recomendado)
git add .
git commit -m "Preparado para producción"
git push

# Opción B: Copiar archivos manualmente
# (Ver sección "Transferir Código al PC Industrial")
```

### 2. En el PC Industrial (Servidor Histórico)

**Opciones para desplegar:**

#### Opción A: Copiar archivos manualmente

1. **Transferir archivos al PC industrial:**
   - Copia todos los archivos `.py` al PC industrial
   - Copia `alarms.json` al PC industrial
   - Copia `requirements.txt` al PC industrial

2. **En el PC industrial, instalar dependencias:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Importar alarmas:**
   ```bash
   python import_alarms.py
   ```

4. **Configurar para que inicie automáticamente:**
   - Ver sección "Configuración de Inicio Automático"

#### Opción B: Usar Git (recomendado)

1. **En el PC industrial (Ubuntu), clonar el repositorio:**
   ```bash
   cd /opt
   sudo git clone <url-del-repositorio> alarms-history
   cd alarms-history
   ```

2. **Ejecutar script de instalación:**
   ```bash
   # Si el script no tiene permisos de ejecución:
   sudo chmod +x install_ubuntu.sh
   sudo ./install_ubuntu.sh
   ```

   O instalar manualmente (ver sección "Ubuntu (PC Industrial)")

> Nota: el script copia todo a `/opt/alarms-history` y crea el servicio
> `alarms-history`. El repo clonado queda en `/home/<usuario>/Bluewave3-Mirage-Server`
> (solo para referencia). El servicio SIEMPRE apunta a `/opt/alarms-history`.
>
> Importante: ejecuta `install_ubuntu.sh` desde el repo en `/home/<usuario>/Bluewave3-Mirage-Server`.
> Si lo ejecutas dentro de `/opt/alarms-history`, los `cp` detectan "mismo fichero"
> y el script se corta antes de crear el servicio.

3. **Configurar conexión al PLC:**
   **Opción rápida (recomendada):**
   ```bash
   sudo /opt/alarms-history/setup_ubuntu.sh
   ```

   **Opción manual:**
   ```bash
   sudo nano /opt/alarms-history/config.py
   # O usar variables de entorno en el servicio systemd
   ```

4. **Iniciar servicio:**
   ```bash
   sudo systemctl start alarms-history
   sudo systemctl enable alarms-history
   ```

#### Actualizar el servidor con cambios nuevos (Git)

Cuando ya existe el repositorio en el PC industrial:

```bash
cd /home/mirage/Bluewave3-Mirage-Server
git pull
./install_ubuntu.sh
sudo systemctl restart alarms-history
```

#### Verificar por SSH (logs y estado del PLC)

Conéctate por SSH al PC industrial y revisa el servicio y los logs:

```bash
ssh mirage@<IP_DEL_PC>
sudo systemctl status alarms-history
sudo journalctl -u alarms-history -n 100 --no-pager
sudo journalctl -u alarms-history -f
```

Para ver el motivo de desconexión, busca mensajes con:

```
PLC desconectado (connect_error: ...)
PLC desconectado (read_errors: ...)
```

Si quieres comprobar el estado de conexión PLC en el histórico:

```bash
sqlite3 "file:/opt/alarms-history/alarms_history.db?mode=ro" \
  "SELECT alarm_id, state, previous_state, timestamp FROM alarms_history \
   WHERE alarm_id='PLC_CONNECTION' ORDER BY timestamp DESC LIMIT 10;"
```

## Configuración en el PC Industrial

### 1. Ajustar Configuración del PLC

Edita `config.py` o usa variables de entorno para configurar la conexión al PLC:

```python
# En config.py o como variables de entorno:
PLC_IP = "192.168.11.11"        # IP del PLC
PLC_PORT = 4840                  # Puerto OPC UA del PLC
PLC_USERNAME = "admin"           # Usuario OPC UA
PLC_PASSWORD = "wago"            # Contraseña OPC UA
POLL_INTERVAL = 0.5              # Intervalo de lectura en segundos
ANALOG_POLL_INTERVAL_SEC = 60    # Intervalo de lectura analógicas (segundos)
```

O usando variables de entorno:
```bash
export PLC_IP="192.168.11.11"
export PLC_PORT="4840"
export PLC_USERNAME="admin"
export PLC_PASSWORD="wago"
export POLL_INTERVAL="0.5"
export ANALOG_POLL_INTERVAL_SEC="60"
```

### 2. Modo puente: BRIDGE_STATIONS y `/etc/alarms-history.env`

**Importante:** El **Server** (este equipo, donde corre `alarms-history`) es el **único** que escribe watchdogs al PLC: el suyo (Historical Data Server) y **uno por cada panel que tenga una conexión WebSocket activa** a este Server. Si un panel no se conecta a este Server (o apunta a otro host en `BRIDGE_WS_URL`), el Server no escribirá su watchdog y ese panel saldrá **rojo** en Network. Por tanto, en **todos** los paneles Display debe configurarse **BRIDGE_WS_URL** con la **IP de este Server** (ej. `ws://192.168.10.89:8765` si el Server es mirage en .98).

Cuando el Server corre en **modo puente** (`USE_BRIDGE=1`), la lista de paneles se configura con **BRIDGE_STATIONS**. El servicio systemd carga las variables desde **`/etc/alarms-history.env`**.

**Dónde está:**  
En despliegues con los scripts de instalación (p. ej. `scripts-despliegue-server`), el script `07-setup-env.sh` pide si usar modo puente y, si es sí, pide **BRIDGE_STATIONS** y escribe todo en `/etc/alarms-history.env`. Si no usaste ese script o quieres cambiar la lista después, edita el fichero directamente:

```bash
sudo nano /etc/alarms-history.env
```

**Formato de BRIDGE_STATIONS:**  
`IP:watchdog_index:nombre` para cada panel, separados por comas (sin espacios). El **watchdog_index** debe ser **4–11** para los 8 paneles (igual que en Display `station_config.py`). El slot 3 = Historical Data Server lo escribe el bridge automáticamente (no se pone en BRIDGE_STATIONS). Señales en PLC: 15001=PLC1, 15002=PLC2, 15003=Server, 15004–15011=paneles (MSB, Bridge PC, Watch Room, ER Lobby, Crew Mess, Chief Eng Cabin, WH Nav, Wing Station).

**Ejemplo correcto (índices 4–11):**
```bash
BRIDGE_STATIONS="192.168.10.200:4:HMI M.S.B.,192.168.10.206:5:HMI Bridge PC,192.168.10.202:6:HMI Watch Room,192.168.10.198:7:HMI Engine Room Lobby,192.168.10.203:8:HMI Crew Mess,192.168.10.199:9:HMI Chief Engineer Cabin,192.168.10.205:10:HMI Wheelhouse Nav,192.168.10.207:11:HMI Wing Station"
```

**Incorrecto (índices 3–10):** usar `24:3`, `206:4`, …, `207:10` hace que MSB escriba en el slot del Server (15003) y los demás queden desplazados. Si tu env ya tiene 3–10, en `config.py` hay normalización que los convierte a 4–11; aun así se recomienda poner **4–11** en `/etc/alarms-history.env` para evitar confusiones.

**Índices en el PLC (OPC UA) – importante:**  
El servidor OPC UA del PLC (WAGO) usa **índices 1-based** en el NodeId al escribir elementos del array `UI_arrSysWatchdog`: `[1]`=15001, `[2]`=15002, `[3]`=Server, `[4]`=MSB, `[5]`–`[11]`=resto de paneles. Por eso el Server escribe con el `watchdog_index` tal cual (4, 5, … 11), no restando 1. En `plc_bridge.py` esto se controla con **`WATCHDOG_NODEID_INDEX_1BASED = True`**; no cambiar a `False` salvo que el PLC use índices 0-based en el NodeId (se verían los verdes en slots incorrectos).

Tras editar, reiniciar el servicio para que cargue la nueva configuración:
```bash
sudo systemctl restart alarms-history
```

**Si tu env tiene 3–10:** puedes dejarlo; `config.py` los normaliza a 4–11. Para que todo coincida con Display y con el PLC (1-based), lo más claro es usar **4–11** en el env.

**Comprobar que se cargó:**  
En los logs deberías ver al conectar un panel algo como `WebSocket conectado: 192.168.10.200 (HMI M.S.B.)`. Si una IP no está en BRIDGE_STATIONS, el Server igual acepta la conexión pero no escribirá su watchdog en el PLC.

### 3. Verificar Conexión al PLC

El monitor se conecta directamente al PLC vía OPC UA. Verifica:

- **Conectividad de red:** `ping 192.168.11.11`
- **Puerto OPC UA:** `telnet 192.168.11.11 4840` (debe estar abierto)
- **Credenciales OPC UA:** Deben coincidir con las del PLC

### 3.1 Ver la base de datos desde la terminal

La base de datos es un archivo SQLite en:
`/opt/alarms-history/alarms_history.db`

**Instalar sqlite3 (si no está instalado):**
```bash
sudo apt-get install -y sqlite3
```

**Abrir en modo solo lectura (recomendado, evita bloqueo):**
```bash
sqlite3 "file:/opt/alarms-history/alarms_history.db?mode=ro"
```

Dentro de sqlite:
```sql
.tables
.timeout 5000
SELECT * FROM alarms_history ORDER BY timestamp DESC LIMIT 10;
SELECT * FROM alarms_catalog LIMIT 5;
```

**Si aparece "database is locked":**
- El servicio está escribiendo. Usa modo solo lectura o detén el servicio:
```bash
sudo systemctl stop alarms-history
sqlite3 /opt/alarms-history/alarms_history.db
# consultas...
sudo systemctl start alarms-history
```

**Alternativa (sin tocar la BD):** usar la API
```bash
curl http://localhost:8000/api/alarms/history?limit=10
```

### 4. Configuración de Inicio Automático

#### Windows (PC Industrial)

**Crear servicio con NSSM (Non-Sucking Service Manager):**

1. Descargar NSSM: https://nssm.cc/download
2. Instalar el servicio:
   ```cmd
   nssm install AlarmsHistoryServer "C:\Python\python.exe" "C:\ruta\al\proyecto\start_server.py"
   nssm set AlarmsHistoryServer AppDirectory "C:\ruta\al\proyecto"
   nssm start AlarmsHistoryServer
   ```

**O crear un script de inicio (.bat):**

```batch
@echo off
cd /d C:\ruta\al\proyecto
python start_server.py
```

Y agregarlo al inicio de Windows (Task Scheduler).

#### Ubuntu (PC Industrial)

**Opción A: Usar script de instalación automática (recomendado):**

```bash
# Desde el directorio del proyecto
sudo ./install_ubuntu.sh
```

Este script:
- Instala dependencias del sistema
- Crea usuario de servicio
- Configura entorno virtual Python
- Instala dependencias Python
- Importa alarmas
- Crea servicio systemd

**Opción B: Instalación manual:**

1. **Instalar dependencias:**
   ```bash
   sudo apt-get update
   sudo apt-get install -y python3 python3-pip python3-venv git
   ```

2. **Crear directorio y usuario:**
   ```bash
   sudo mkdir -p /opt/alarms-history
   sudo useradd -r -s /bin/false -d /opt/alarms-history alarms
   sudo chown alarms:alarms /opt/alarms-history
   ```

3. **Copiar archivos:**
   ```bash
   sudo cp *.py /opt/alarms-history/
   sudo cp requirements.txt /opt/alarms-history/
   sudo cp alarms.json /opt/alarms-history/
   sudo chown -R alarms:alarms /opt/alarms-history
   ```

4. **Configurar entorno virtual:**
   ```bash
   cd /opt/alarms-history
   sudo -u alarms python3 -m venv venv
   sudo -u alarms venv/bin/pip install --upgrade pip
   sudo -u alarms venv/bin/pip install -r requirements.txt
   ```

5. **Importar alarmas:**
   ```bash
   sudo -u alarms venv/bin/python import_alarms.py
   ```

6. **Crear servicio systemd:**
   ```bash
   sudo nano /etc/systemd/system/alarms-history.service
   ```
   
   Contenido:
   ```ini
   [Unit]
   Description=Alarms History Server
   After=network.target

   [Service]
   Type=simple
   User=alarms
   WorkingDirectory=/opt/alarms-history
   Environment="PATH=/opt/alarms-history/venv/bin"
   ExecStart=/opt/alarms-history/venv/bin/python /opt/alarms-history/start_server.py
   Restart=always
   RestartSec=10
   StandardOutput=journal
   StandardError=journal

   [Install]
   WantedBy=multi-user.target
   ```

7. **Activar servicio:**
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable alarms-history.service
   sudo systemctl start alarms-history.service
   ```

8. **Verificar estado:**
   ```bash
   sudo systemctl status alarms-history
   sudo journalctl -u alarms-history -f
   ```

## Verificación Post-Despliegue

### 1. Verificar que el Monitor está Conectado

Revisa los logs del monitor:
```bash
# Deberías ver:
# ✅ Conectado al WebSocket del AMS
# 📝 Alarma X: 0 → 1  (cuando hay cambios)
```

### 2. Verificar que la API Responde

```bash
# Desde el PC industrial o desde otro PC en la red:
curl http://localhost:8000/health

# O desde un navegador:
http://<IP_PC_INDUSTRIAL>:8000/docs
```

### 3. Verificar que se Registran Cambios

```bash
# Consultar histórico:
curl http://localhost:8000/api/alarms/history?limit=10

# Deberías ver registros de cambios de estado
```

## Estructura de Archivos en PC Industrial

```
C:\AlarmsHistory\  (o /opt/alarms-history en Linux)
├── alarms.json              # Archivo de definiciones
├── alarms_history.db         # Base de datos (se crea automáticamente)
├── database.py
├── import_alarms.py
├── alarm_monitor.py
├── api_server.py
├── config.py
├── start_server.py
├── requirements.txt
└── logs/                     # (opcional) Carpeta para logs
```

## Preguntas Frecuentes

### ¿El AMS y el Historical Server deben estar en el mismo PC?

**No necesariamente.** Pueden estar en PCs diferentes siempre que:
- El Historical Server pueda conectarse al WebSocket del AMS (puerto 8765)
- Ambos estén en la misma red o haya conectividad de red

### ¿Qué puertos necesito abrir en el firewall?

- **Puerto 8000:** Para la API REST (si quieres acceder desde otros PCs)
- **Puerto 8765:** Solo si el AMS está en otro servidor (para WebSocket)

### ¿Puedo ejecutar el Historical Server en el mismo PC que el AMS?

**Sí, es la configuración más común y recomendada.** Ambos pueden correr en el mismo PC industrial.

### ¿Cómo actualizo el código en producción?

1. **Si usas Git:**
   ```bash
   cd /ruta/al/proyecto
   git pull
   # Reiniciar servicio
   ```

2. **Si copias manualmente:**
   - Detener el servicio
   - Copiar nuevos archivos
   - Reiniciar el servicio

## Troubleshooting

### El monitor no se conecta al PLC

1. Verifica conectividad de red: `ping <PLC_IP>`
2. Verifica que el puerto OPC UA esté abierto: `telnet <PLC_IP> 4840` o `nc -zv <PLC_IP> 4840`
3. Verifica las credenciales en `config.py` (username/password)
4. Verifica que el PLC no tenga demasiadas sesiones abiertas (error "TooManySessions")
5. Revisa los logs del monitor para ver el error específico

### La API no responde

1. Verifica que el servidor esté corriendo: `netstat -an | findstr 8000`
2. Revisa logs del servidor
3. Verifica firewall

### No se registran cambios de estado

1. Verifica que el monitor esté conectado (logs)
2. Verifica que el AMS esté enviando actualizaciones de alarmas
3. Verifica permisos de escritura en la base de datos
