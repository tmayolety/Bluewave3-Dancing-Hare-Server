"""
Archivo de configuración para el servidor de datos históricos.
"""
import os
from typing import Optional

# Configuración de base de datos
DATABASE_PATH: str = os.getenv("DATABASE_PATH", "alarms_history.db")
# Runtime config de alarmas (separado del histórico para evitar bloqueos)
RUNTIME_CONFIG_DB_PATH: str = os.getenv("RUNTIME_CONFIG_DB_PATH", "alarm_runtime.db")

# Configuración del PLC (primario y respaldo para failover)
PLC_IP: str = os.getenv("PLC_IP", "192.168.10.123")
PLC_PRIMARY_IP: str = os.getenv("PLC_PRIMARY_IP", os.getenv("PLC_IP", "192.168.10.123"))
PLC_BACKUP_IP: Optional[str] = (os.getenv("PLC_BACKUP_IP", "192.168.10.102") or "").strip() or None
# Lista de IPs a intentar en orden: primero primario, luego respaldo (si está definido)
PLC_IPS: list = [PLC_PRIMARY_IP] + ([PLC_BACKUP_IP] if PLC_BACKUP_IP else [])

# Modbus TCP: puerto 502 señales; 503 dedicado a alarmas
MODBUS_PLC_PORT: int = int(os.getenv("MODBUS_PLC_PORT", os.getenv("PLC_PORT", "502")))
MODBUS_ALARM_PORT: int = int(os.getenv("MODBUS_ALARM_PORT", "503"))
MODBUS_SLAVE_ID: int = int(os.getenv("MODBUS_SLAVE_ID", "1"))
# Timeout por petición Modbus (lectura/escritura). 1.0 = máximo 1s de espera por ciclo cuando el PLC no responde (evita picos de 3s).
MODBUS_TIMEOUT: float = float(os.getenv("MODBUS_TIMEOUT", "1.0"))
# Timeout para connect() al PLC; más corto que antes para no bloquear ciclos cuando el PLC está caído.
MODBUS_CONNECT_TIMEOUT: float = float(os.getenv("MODBUS_CONNECT_TIMEOUT", "2.0"))
# Direcciones base si signals.json no tiene "address": digital = base + (position-1)//16, bit = (position-1)%16; analog = 2 regs por señal
MODBUS_INPUT_BASE: int = int(os.getenv("MODBUS_INPUT_BASE", "0"))
MODBUS_ANALOG_BASE: int = int(os.getenv("MODBUS_ANALOG_BASE", "500"))
MODBUS_ALARM_BASE: int = int(os.getenv("MODBUS_ALARM_BASE", "0"))
MODBUS_ALARM_COUNT: int = int(os.getenv("MODBUS_ALARM_COUNT", "511"))
MODBUS_MAX_CHUNK_SIZE: int = int(os.getenv("MODBUS_MAX_CHUNK_SIZE", "125"))
# Cuántos chunks de señales leer en paralelo (1 = secuencial, estable como QModMaster; 2–4 = más rápido si el PLC lo tolera).
MODBUS_SIGNAL_CHUNKS_CONCURRENCY: int = max(1, min(int(os.getenv("MODBUS_SIGNAL_CHUNKS_CONCURRENCY", "1")), 8))
# Float 32-bit (dos words): True = little-endian (LSW primero, como QModMaster "Little"), False = big-endian
MODBUS_FLOAT_LITTLE_ENDIAN: bool = os.getenv("MODBUS_FLOAT_LITTLE_ENDIAN", "true").lower() == "true"
# Holding: inhibit, watchdog, pushbuttons (offsets respecto a una base si el PLC los agrupa)
MODBUS_HOLDING_INHIBIT_BASE: int = int(os.getenv("MODBUS_HOLDING_INHIBIT_BASE", "1000"))
# Holding 1000 en puerto 503: bit 0 = MUTE, bit 1 = Unattended, bit 2 = Engineer Alarm
MODBUS_ALARM_HOLDING_MUTE: int = int(os.getenv("MODBUS_ALARM_HOLDING_MUTE", "1000"))
# Input 1000/1001 puerto 503: 1000 = estado, 1001 = timer Unattended (ms)
MODBUS_ALARM_HOLDING_TIMER_MS: int = int(os.getenv("MODBUS_ALARM_HOLDING_TIMER_MS", "1001"))
MODBUS_HOLDING_WATCHDOG_BASE: int = int(os.getenv("MODBUS_HOLDING_WATCHDOG_BASE", "1100"))
MODBUS_HOLDING_PB_ALARMS_BASE: int = int(os.getenv("MODBUS_HOLDING_PB_ALARMS_BASE", "1200"))

PLC_PORT: int = MODBUS_PLC_PORT  # alias (p. ej. env PLC_PORT)

USE_SIGNAL_ID_AS_INDEX: bool = os.getenv("USE_SIGNAL_ID_AS_INDEX", "true").lower() == "true"

# Configuración de lectura
POLL_INTERVAL: float = float(os.getenv("POLL_INTERVAL", "0.5"))  # Intervalo de lectura en segundos
ANALOG_POLL_INTERVAL_SEC: float = float(os.getenv("ANALOG_POLL_INTERVAL_SEC", "60"))

# Configuración de la API
API_HOST: str = os.getenv("API_HOST", "0.0.0.0")
API_PORT: int = int(os.getenv("API_PORT", "8000"))

# Retención histórico: borrar datos con más de N días (purga automática cada 24h)
HISTORY_RETENTION_DAYS: int = int(os.getenv("HISTORY_RETENTION_DAYS", "90"))
PURGE_INTERVAL_HOURS: float = float(os.getenv("PURGE_INTERVAL_HOURS", "24"))

# Configuración de reconexión (valores bajos para restablecer rápido al reconectar cable/red)
RECONNECT_DELAY: int = int(os.getenv("RECONNECT_DELAY", "5"))
RECONNECT_INITIAL_DELAY_SEC: float = float(os.getenv("RECONNECT_INITIAL_DELAY_SEC", "2.0"))
RECONNECT_MAX_DELAY_SEC: float = float(os.getenv("RECONNECT_MAX_DELAY_SEC", "20.0"))

# Puente WebSocket (paneles Display se conectan aquí en lugar del PLC)
BRIDGE_WEBSOCKET_PORT: int = int(os.getenv("BRIDGE_WEBSOCKET_PORT", "8765"))
BRIDGE_WEBSOCKET_SEND_INTERVAL: float = float(os.getenv("BRIDGE_WEBSOCKET_SEND_INTERVAL", "0.15"))
# Seguridad anti-congelación visual: si un cliente pasa este tiempo sin deltas,
# se fuerza una resincronización completa para mantener sensación de tiempo real.
BRIDGE_MAX_STALE_SEC: float = float(os.getenv("BRIDGE_MAX_STALE_SEC", "0.5"))
# Enviar snapshot completo cada N ciclos de envío WS (0 = desactivado; solo full en ciclo 1, resync cada 20 y por BRIDGE_MAX_STALE_SEC).
BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES: int = int(os.getenv("BRIDGE_FULL_SNAPSHOT_EVERY_N_CYCLES", "0"))
# Resincronización de deltas (cada N ciclos de envío se envían todas las señales/alarmas).
# Valores bajos = más fluido pero más tráfico; 20 con send_interval=0.15 ≈ cada 3s.
DIGITAL_RESYNC_INTERVAL_CYCLES: int = int(os.getenv("DIGITAL_RESYNC_INTERVAL_CYCLES", "20"))
ALARM_RESYNC_INTERVAL_CYCLES: int = int(os.getenv("ALARM_RESYNC_INTERVAL_CYCLES", "20"))

# Bombas (con Modbus se pueden mapear por dirección si el PLC las expone)
PUMP_STRUCTURES: tuple = (
    "stHydrophorePump1", "stHydrophorePump2", "stBlackWaterOBDischargePump",
    "stFuelTransferPump2", "stFuelTransferPump1", "stCleanOilPump", "stDirtyOilPump",
    "stSanitaryPump1", "stSanitaryPump2", "stHotWaterCircPump1", "stHotWaterCircPump2",
    "stGreyWaterPump1", "stGreyWaterPump2", "stDeckWasherPump", "stFirePump",
    "stBilgePump", "stBlackWaterPump2",
)
PUMP_READ_FIELDS: tuple = ("udiTotalHours",)
# Paneles que se conectan al puente: IP -> watchdog_index (4-11). 3 = Server.
# Formato BRIDGE_STATIONS: "IP:watchdog_index:nombre" separados por coma.
BRIDGE_STATION_CONFIG: dict = {}
_stations_env = os.getenv("BRIDGE_STATIONS", "")
if _stations_env:
    for part in _stations_env.split(","):
        part = part.strip()
        if not part:
            continue
        tokens = part.split(":")
        if len(tokens) >= 2:
            ip = tokens[0].strip()
            try:
                wd_idx = int(tokens[1].strip())
                name = tokens[2].strip() if len(tokens) > 2 else ip
                BRIDGE_STATION_CONFIG[ip] = {"name": name, "watchdog_index": wd_idx}
            except (ValueError, IndexError):
                pass
    # Normalizar 3-10 → 4-11 para que coincida con Display y con escritura en PLC (NodeId 1-based: [4]=MSB, [7]=ER, [8]=Crew)
    if BRIDGE_STATION_CONFIG:
        idxs = [c.get("watchdog_index") for c in BRIDGE_STATION_CONFIG.values() if c.get("watchdog_index") is not None]
        if not idxs:
            pass
        elif min(idxs) == 3 and max(idxs) <= 10:
            # Formato antiguo 3-10: 3=Server(no panel), 4-10=paneles → convertir a 4-11 (3→4, 6→7, 7→8)
            for ip, cfg in list(BRIDGE_STATION_CONFIG.items()):
                w = cfg.get("watchdog_index")
                if w is not None:
                    BRIDGE_STATION_CONFIG[ip] = {**cfg, "watchdog_index": w + 1}
        else:
            # Si hay 6 o 7 pero no 5, están usando 6/7 como "slot" y escriben uno menos; convertir 6→7, 7→8
            idx_set = set(idxs)
            if (6 in idx_set or 7 in idx_set) and 5 not in idx_set:
                for ip, cfg in list(BRIDGE_STATION_CONFIG.items()):
                    w = cfg.get("watchdog_index")
                    if w is not None and w >= 6:
                        BRIDGE_STATION_CONFIG[ip] = {**cfg, "watchdog_index": w + 1}
if not BRIDGE_STATION_CONFIG:
    # Valores por defecto Mirage (mismo que station_config en Display). Índices 4-11 = paneles.
    # Panel de fallback a PLC directo: 192.168.10.200 (MSWD).
    BRIDGE_STATION_CONFIG = {
        "192.168.10.200": {"name": "MSWD", "watchdog_index": 4},
        "192.168.10.198": {"name": "ER Lobby", "watchdog_index": 5},
        "192.168.10.199": {"name": "Chief Eng Cabin", "watchdog_index": 6},
        "192.168.10.202": {"name": "WATCHROOM", "watchdog_index": 7},
        "192.168.10.203": {"name": "Crew Mess", "watchdog_index": 8},
        "192.168.10.205": {"name": "WH NAV", "watchdog_index": 9},
        "192.168.10.206": {"name": "Bridge Console BW3", "watchdog_index": 10},
        "192.168.10.207": {"name": "Wing Station", "watchdog_index": 11},
    }

# Configuración de logging
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
