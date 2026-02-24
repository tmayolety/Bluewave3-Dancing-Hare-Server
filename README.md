# Bluewave3 Mirage - Servidor de Datos Históricos

Servidor de datos históricos para el sistema AMS (Asset Management System). Este servidor se encarga de:

1. **Importar alarmas** desde `alarms.json` a la base de datos
2. **Monitorear cambios de estado** de alarmas en tiempo real conectándose directamente al PLC vía OPC UA
3. **Almacenar histórico** de todos los cambios de estado en una base de datos
4. **Proporcionar API REST** para consultar el histórico de alarmas

## Estructura del Proyecto

```
.
├── alarms.json              # Archivo con definiciones de alarmas
├── database.py              # Módulo de base de datos (SQLite)
├── import_alarms.py         # Script para importar alarmas desde JSON
├── alarm_monitor.py         # Monitor que se conecta directamente al PLC vía OPC UA
├── api_server.py            # API REST (FastAPI) para consultar histórico
├── config.py                # Configuración del servidor
├── requirements.txt         # Dependencias Python
└── README.md               # Este archivo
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

**Ver guía completa de despliegue en [DEPLOYMENT.md](DEPLOYMENT.md)**

Resumen rápido:
1. Transferir archivos al PC industrial
2. Instalar dependencias: `pip install -r requirements.txt`
3. Importar alarmas: `python import_alarms.py`
4. Configurar inicio automático (ver DEPLOYMENT.md)
5. Iniciar servidor: `python start_server.py`

## Uso

### 1. Importar Alarmas

Primero, importa las alarmas desde el archivo JSON:

```bash
python import_alarms.py
```

Esto creará la base de datos `alarms_history.db` (si no existe) y importará todas las alarmas del archivo JSON.

### 2. Configurar Conexión al PLC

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

### 3. Iniciar Monitor de Alarmas

El monitor se conecta directamente al PLC vía OPC UA y registra todos los cambios de estado:

```bash
python alarm_monitor.py
```

**Nota:** Asegúrate de que:
- El PLC esté accesible en la red
- Las credenciales OPC UA sean correctas
- El puerto 4840 esté abierto

### 4. Iniciar Servidor Completo (Monitor + API)

Para iniciar tanto el monitor como la API en un solo comando:

```bash
python start_server.py
```

Esto iniciará:
- El monitor de alarmas (conectado al WebSocket del AMS)
- La API REST (en el puerto 8000 por defecto)

### 5. Iniciar Componentes por Separado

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

# Logging
export LOG_LEVEL="INFO"
```

O modifica directamente `config.py`.

## Ejecución en Producción

Para ejecutar en producción, se recomienda usar un servidor WSGI/ASGI como Gunicorn con Uvicorn:

```bash
pip install gunicorn
gunicorn api_server:app -w 4 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
```

O usar directamente uvicorn con múltiples workers:

```bash
uvicorn api_server:app --host 0.0.0.0 --port 8000 --workers 4
```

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

- El monitor de alarmas se conecta **directamente al PLC vía OPC UA** y registra **todos** los cambios de estado automáticamente.
- **No requiere el AMS Server** para funcionar - se conecta directamente al PLC.
- La base de datos se crea automáticamente la primera vez que se ejecuta el servidor.
- Los cambios de estado solo se registran si hay un cambio real (no se duplican estados iguales).
- La API incluye documentación interactiva en `/docs` (Swagger UI) y `/redoc` (ReDoc).
- Puedes ejecutar el monitor y la API por separado o juntos usando `start_server.py`.
- El intervalo de lectura por defecto es 0.5 segundos (configurable en `POLL_INTERVAL`).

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
