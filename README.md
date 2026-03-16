# Bluewave3 Mirage - Servidor de Datos Históricos

Servidor de datos históricos para el sistema AMS (Asset Management System). Este servidor se encarga de:

1. **Importar alarmas** desde `alarms.json` a la base de datos
2. **Monitorear cambios de estado** de alarmas en tiempo real (directamente al PLC o vía puente)
3. **Almacenar histórico** de todos los cambios de estado en una base de datos
4. **Proporcionar API REST** para consultar el histórico de alarmas
5. **Modo puente (opcional):** una sola conexión OPC UA al PLC; los paneles Display se conectan por WebSocket aquí

## Estructura del Proyecto

```
.
├── alarms.json              # Definiciones de alarmas
├── signals.json             # Catálogo de señales
├── events.json              # Catálogo de eventos
├── database.py              # Base de datos (SQLite)
├── import_alarms.py         # Importar alarmas desde JSON
├── alarm_monitor.py         # Monitor PLC / historiador (alarmas, eventos, analógicas)
├── plc_bridge.py            # Puente OPC UA + WebSocket (mismo protocolo que Display)
├── api_server.py            # API REST (FastAPI)
├── config.py                # Configuración
├── start_server.py          # Punto de entrada (puente o monitor + API)
├── requirements.txt         # Dependencias Python
├── install_ubuntu.sh        # Instalación en /opt (Ubuntu)
├── update_to_opt.sh         # Actualizar /opt tras git pull
├── README.md                # Este archivo
├── DEPLOYMENT.md            # Guía de despliegue
├── BRIDGE_PERFORMANCE.md    # Rendimiento y diagnóstico del puente
└── ARCHITECTURE_READINESS.md # Checklist arquitectura puente + Display
```

## Instalación

### En tu PC de Desarrollo (Actual)

1. **Instalar dependencias:**

```bash
pip install -r requirements.txt
```

2. **Importar alarmas iniciales (opcional, para probar):**

```bash
python import_alarms.py
```

3. **Probar localmente:**

```bash
python start_server.py
```

### En el PC Industrial (Servidor de Producción)

**Despliegue desde cero:** ver **[DEPLOYMENT.md](DEPLOYMENT.md)**.

Resumen:
1. Clonar el repo en el PC industrial (p. ej. `~/Bluewave3-Mirage-Server`), **no** en `/opt`.
2. Instalar: `sudo ./install_ubuntu.sh` (copia todo a `/opt/alarms-history` y crea el servicio).
3. Configurar: `sudo /opt/alarms-history/setup_ubuntu.sh` (PLC, modo puente, BRIDGE_STATIONS).
4. Iniciar: `sudo systemctl start alarms-history` y `sudo systemctl enable alarms-history`.

**Importante — Actualizar después de `git pull`:**  
El servicio **siempre** ejecuta el código en `/opt/alarms-history/`. Si haces `git pull` en el repo, debes copiar el código a `/opt` y reiniciar; si no, los cambios no se aplican.

```bash
cd ~/Bluewave3-Mirage-Server   # o la ruta de tu repo
git pull
sudo ./update_to_opt.sh
```

Si no tienes `update_to_opt.sh`: `sudo cp *.py /opt/alarms-history/` y `sudo systemctl restart alarms-history`.

## Uso

### 1. Importar Alarmas

Primero, importa las alarmas desde el archivo JSON:

```bash
python import_alarms.py
```

Esto creará la base de datos `alarms_history.db` (si no existe) y importará todas las alarmas del archivo JSON.

### 2. Modo puente (recomendado cuando hay varios paneles)

Para que el PLC solo soporte una conexión OPC UA y los paneles Display se conecten al Server por WebSocket:

```bash
export USE_BRIDGE=1
export BRIDGE_STATIONS="192.168.10.200:4:HMI M.S.B.,192.168.10.206:5:HMI Bridge PC"  # IP:watchdog_index:nombre (4-11=paneles; 3=Server, lo escribe el bridge)
python start_server.py
```

- **USE_BRIDGE=1**: inicia el puente (WebSocket en el puerto 8765 por defecto) y el historiador recibe alarmas/eventos desde el puente.
- **BRIDGE_STATIONS**: lista de paneles (IP, índice de watchdog en `UI_arrSysWatchdog`, nombre). El puente escribe el watchdog por cada panel conectado.  
  **Dónde configurarlo:** en el PC del Server, fichero **`/etc/alarms-history.env`** (o al ejecutar `07-setup-env.sh` de los scripts de despliegue). Formato: `IP:watchdog_index:nombre` separados por comas. Ver [DEPLOYMENT.md](DEPLOYMENT.md) sección "Modo puente: BRIDGE_STATIONS".

En Mirage, el panel de fallback a PLC directo cuando el Server no está es el HMI M.S.B. (192.168.10.200, watchdog_index 4). Configurar ese panel en Display para que lea del Server y, si el Server no está disponible, conecte directamente al PLC. Los índices en BRIDGE_STATIONS deben ser **4–11** (igual que en Display `station_config.py`). El PLC (WAGO OPC UA) usa índices **1-based** en el NodeId del array; en DEPLOYMENT.md sección "Modo puente" se explica y la constante `WATCHDOG_NODEID_INDEX_1BASED` en `plc_bridge.py`.

### 3. Configurar Conexión al PLC

Edita `config.py` o usa variables de entorno para configurar la conexión al PLC:

```bash
# Variables de entorno (recomendado)
export PLC_IP="192.168.11.11"
export PLC_PORT="4840"
export PLC_USERNAME="admin"
export PLC_PASSWORD="wago"
export POLL_INTERVAL="0.5"  # Intervalo de lectura en segundos
```

O edita directamente `config.py`.

### 4. Iniciar Monitor de Alarmas

El monitor se conecta directamente al PLC vía OPC UA y registra todos los cambios de estado:

```bash
python alarm_monitor.py
```

**Nota:** Asegúrate de que:
- El PLC esté accesible en la red
- Las credenciales OPC UA sean correctas
- El puerto 4840 esté abierto

### 5. Iniciar Servidor Completo (Monitor o Puente + API)

Para iniciar tanto el monitor como la API en un solo comando:

```bash
python start_server.py
```

Esto iniciará:
- El monitor de alarmas (conectado al WebSocket del AMS)
- La API REST (en el puerto 8000 por defecto)

### 6. Iniciar Componentes por Separado

**Solo Monitor:**

```bash
python alarm_monitor.py
```

**Solo API Server:**

```bash
python api_server.py
```

O usando uvicorn directamente:

```bash
uvicorn api_server:app --host 0.0.0.0 --port 8000
```

La API estará disponible en:
- **API:** http://localhost:8000/api
- **Documentación interactiva:** http://localhost:8000/docs
- **Documentación alternativa:** http://localhost:8000/redoc

## API Endpoints

### Obtener Histórico de Alarmas

```http
GET /api/alarms/history?limit=100
```

**Parámetros:**
- `limit` (opcional): Número máximo de registros (default: 100, max: 1000)
- `offset` (opcional): Offset para paginación (default: 0)
- `alarm_id` (opcional): Filtrar por ID de alarma específica
- `state` (opcional): Filtrar por estado (0-4)
- `start_date` (opcional): Fecha de inicio (ISO format: YYYY-MM-DDTHH:MM:SS)
- `end_date` (opcional): Fecha de fin (ISO format: YYYY-MM-DDTHH:MM:SS)

**Ejemplos:**

```bash
# Últimas 100 alarmas
curl http://localhost:8000/api/alarms/history?limit=100

# Alarmas de una alarma específica
curl http://localhost:8000/api/alarms/history?alarm_id=41

# Alarmas activas (state=1)
curl http://localhost:8000/api/alarms/history?state=1

# Alarmas en un rango de fechas
curl "http://localhost:8000/api/alarms/history?start_date=2024-01-01T00:00:00&end_date=2024-01-31T23:59:59"
```

### Obtener Histórico de una Alarma Específica

```http
GET /api/alarms/{alarm_id}/history?limit=50
```

**Ejemplo:**

```bash
curl http://localhost:8000/api/alarms/41/history?limit=50
```

### Obtener Estadísticas

```http
GET /api/alarms/statistics
```

**Parámetros opcionales:**
- `alarm_id`: Filtrar por ID de alarma
- `start_date`: Fecha de inicio
- `end_date`: Fecha de fin

**Ejemplo:**

```bash
curl http://localhost:8000/api/alarms/statistics
```

### Obtener Catálogo de Alarmas

```http
GET /api/alarms/catalog
```

**Ejemplo:**

```bash
curl http://localhost:8000/api/alarms/catalog
```

### Obtener Histórico de Señales Analógicas

```http
GET /api/signals/analog/history?limit=200
```

**Parámetros:**
- `limit` (opcional): Número máximo de registros (default: 100, max: 5000)
- `offset` (opcional): Offset para paginación
- `signal_id` (opcional): Filtrar por ID de señal
- `start_date` / `end_date` (opcional): Rango de fechas (ISO format)

**Ejemplo:**
```bash
curl http://localhost:8000/api/signals/analog/history?limit=200
```

### Obtener Catálogo de Señales Analógicas

```http
GET /api/signals/analog/catalog
```

**Ejemplo:**
```bash
curl http://localhost:8000/api/signals/analog/catalog
```

## Estados de Alarma

Los estados de alarma son:

- `0`: NO_ACTIVE - Alarma no activa
- `1`: ACTIVE - Alarma activa
- `2`: ACKNOWLEDGED - Alarma reconocida
- `3`: RESET - Alarma reseteada
- `4`: ACKNOWLEDGED_RESET - Alarma reconocida y reseteada

## Base de Datos

El servidor usa SQLite por defecto (archivo `alarms_history.db`). La base de datos contiene:

### Tabla `alarms_catalog`
Catálogo de alarmas importadas desde `alarms.json`:
- `alarm_id`: ID único de la alarma
- `description`: Descripción de la alarma
- `group_name`: Grupo al que pertenece
- `type`: Tipo de alarma
- `signal_id`: ID de la señal asociada
- `operator`: Operador de comparación
- `condition_value`: Valor de condición

### Tabla `alarms_history`
Histórico de cambios de estado:
- `id`: ID único del registro
- `alarm_id`: ID de la alarma
- `state`: Nuevo estado (0-4)
- `previous_state`: Estado anterior
- `timestamp`: Fecha y hora del cambio

## Configuración

Puedes configurar el servidor mediante variables de entorno:

```bash
# Base de datos
export DATABASE_PATH="alarms_history.db"

# PLC (OPC UA)
export PLC_IP="192.168.11.11"
export PLC_PORT="4840"
export PLC_USERNAME="admin"
export PLC_PASSWORD="wago"
export POLL_INTERVAL="0.5"
export ANALOG_POLL_INTERVAL_SEC="60"

# API Server
export API_HOST="0.0.0.0"
export API_PORT="8000"

# Reconexión
export RECONNECT_DELAY="5"

# Modo puente (USE_BRIDGE=1)
export BRIDGE_WEBSOCKET_PORT="8765"
export BRIDGE_WEBSOCKET_SEND_INTERVAL="0.1"
export BRIDGE_OPCUA_MIN_INTERVAL="0.05"
export BRIDGE_STATIONS="192.168.10.200:4:HMI M.S.B.,192.168.10.206:5:HMI Bridge PC"

# Logging
export LOG_LEVEL="INFO"
```

O modifica directamente `config.py`.

## Ejecución en Producción

En el PC industrial el servicio se ejecuta con **systemd** desde `/opt/alarms-history/` (ver DEPLOYMENT.md). El proceso arranca con `start_server.py`, que inicia el puente OPC UA (si USE_BRIDGE=1), el historiador y la API. Un solo proceso atiende todo; no hace falta Gunicorn ni múltiples workers.

## Ejemplos de Uso

Puedes ver ejemplos de cómo usar la API en `example_api_usage.py`:

```bash
python example_api_usage.py
```

Este script muestra ejemplos de:
- Obtener últimas 100 alarmas
- Obtener histórico de una alarma específica
- Filtrar alarmas por estado
- Obtener estadísticas
- Consultar catálogo de alarmas

## Notas

- En **modo puente** (USE_BRIDGE=1) el Server es el único cliente OPC UA al PLC; los Display se conectan por WebSocket al Server. El historiador recibe los datos del puente en el mismo proceso.
- Sin puente, el monitor se conecta **directamente al PLC vía OPC UA** y registra todos los cambios de estado.
- **No requiere el AMS Server** para funcionar — se conecta directamente al PLC (o actúa como puente).
- La base de datos se crea automáticamente la primera vez que se ejecuta el servidor.
- Los cambios de estado solo se registran si hay un cambio real (no se duplican estados iguales).
- La API incluye documentación interactiva en `/docs` (Swagger UI) y `/redoc` (ReDoc).
- Puedes ejecutar el monitor y la API por separado o juntos usando `start_server.py`.
- El intervalo de lectura por defecto es 0.5 segundos (configurable en `POLL_INTERVAL`).
- **Rendimiento del puente:** ver [BRIDGE_PERFORMANCE.md](BRIDGE_PERFORMANCE.md) para logs de diagnóstico ([ALARM], [ACQ], [WS], [PERF]) y cuellos de botella.

## Troubleshooting

### El monitor no se conecta al PLC

1. Verifica conectividad de red: `ping <PLC_IP>`
2. Verifica que el puerto OPC UA esté abierto: `telnet <PLC_IP> 4840` o `nc -zv <PLC_IP> 4840`
3. Verifica las credenciales en `config.py` (username/password deben ser correctos)
4. Verifica que el PLC no tenga demasiadas sesiones abiertas (error "TooManySessions")
5. Revisa los logs del monitor para ver el error específico

### La API no responde

1. Verifica que el servidor esté corriendo: `curl http://localhost:8000/health`
2. Verifica los logs del servidor
3. Verifica que la base de datos exista y tenga datos

### No se registran cambios de estado

1. Verifica que el monitor esté corriendo y conectado al PLC
2. Verifica que el PLC esté enviando datos en `arrAlarmsStates` (GlobalOPC)
3. Verifica los logs del monitor para ver si hay errores
4. Verifica que las alarmas estén cambiando de estado en el PLC
