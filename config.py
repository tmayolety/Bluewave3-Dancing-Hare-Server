"""
Archivo de configuración para el servidor de datos históricos.
"""
import os
from typing import Optional

# Configuración de base de datos
DATABASE_PATH: str = os.getenv("DATABASE_PATH", "alarms_history.db")

# Configuración del PLC (OPC UA)
PLC_IP: str = os.getenv("PLC_IP", "192.168.10.102")
PLC_PORT: int = int(os.getenv("PLC_PORT", "4840"))
PLC_USERNAME: str = os.getenv("PLC_USERNAME", "admin")
PLC_PASSWORD: str = os.getenv("PLC_PASSWORD", "wago")
OPCUA_NAMESPACE: int = int(os.getenv("OPCUA_NAMESPACE", "4"))
# Mismo path que Display: Application.OPC_UA (array único arrRealValues para digital+analog, arrAlarmsStates, UI_arrInhibitInput)
OPCUA_GLOBALVARS_BASE_PATH: str = os.getenv(
    "OPCUA_GLOBALVARS_BASE_PATH",
    "|var|WAGO 750-8213 PFC200 G2 2ETH CAN.Application.OPC_UA"
)
OPCUA_ALARMS_BASE_PATH: str = os.getenv(
    "OPCUA_ALARMS_BASE_PATH",
    OPCUA_GLOBALVARS_BASE_PATH
)
OPCUA_ALARM_ARRAY_NAME: str = os.getenv("OPCUA_ALARM_ARRAY_NAME", "arrAlarmsStates")
# Inhibit: mismo array que escritura (lectura y escritura en UI_arrInhibitInput). Índice 0-based como arrAlarmsStates.
OPCUA_INHIBIT_INPUT_ARRAY_NAME: str = os.getenv("OPCUA_INHIBIT_INPUT_ARRAY_NAME", "UI_arrInhibitInput")
# Legacy: si se prefiere leer de un array de feedback distinto (arrInhibitFbkInt), configurar aquí
OPCUA_INHIBIT_FBK_ARRAY_NAME: str = os.getenv("OPCUA_INHIBIT_FBK_ARRAY_NAME", OPCUA_INHIBIT_INPUT_ARRAY_NAME)
# Eventos: mismo dispositivo por defecto
OPCUA_EVENTS_BASE_PATH: str = os.getenv(
    "OPCUA_EVENTS_BASE_PATH",
    OPCUA_GLOBALVARS_BASE_PATH
)
OPCUA_EVENTS_ARRAY_NAME: str = os.getenv("OPCUA_EVENTS_ARRAY_NAME", "arrEvents")
# Array único de señales (digital + analog) como en Display
OPCUA_ANALOG_ARRAY_NAME: str = os.getenv("OPCUA_ANALOG_ARRAY_NAME", "arrRealValues")
USE_SIGNAL_ID_AS_INDEX: bool = os.getenv("USE_SIGNAL_ID_AS_INDEX", "true").lower() == "true"
# Señal de estado del PLC Eaton en GlobalOPC (por si el PLC la renombra)
OPCUA_EATON_STATE_SIGNAL: str = os.getenv("OPCUA_EATON_STATE_SIGNAL", "iPlcEatonState")

# Configuración de lectura
POLL_INTERVAL: float = float(os.getenv("POLL_INTERVAL", "0.5"))  # Intervalo de lectura en segundos
ANALOG_POLL_INTERVAL_SEC: float = float(os.getenv("ANALOG_POLL_INTERVAL_SEC", "60"))

# Configuración de la API
API_HOST: str = os.getenv("API_HOST", "0.0.0.0")
API_PORT: int = int(os.getenv("API_PORT", "8000"))

# Configuración de reconexión
RECONNECT_DELAY: int = int(os.getenv("RECONNECT_DELAY", "5"))
RECONNECT_INITIAL_DELAY_SEC: float = float(os.getenv("RECONNECT_INITIAL_DELAY_SEC", "5.0"))
RECONNECT_MAX_DELAY_SEC: float = float(os.getenv("RECONNECT_MAX_DELAY_SEC", "60.0"))
OPCUA_CALL_TIMEOUT: float = float(os.getenv("OPCUA_CALL_TIMEOUT", "25.0"))

# Puente WebSocket (paneles Display se conectan aquí en lugar del PLC)
BRIDGE_WEBSOCKET_PORT: int = int(os.getenv("BRIDGE_WEBSOCKET_PORT", "8765"))
BRIDGE_WEBSOCKET_SEND_INTERVAL: float = float(os.getenv("BRIDGE_WEBSOCKET_SEND_INTERVAL", "0.1"))
BRIDGE_OPCUA_MIN_INTERVAL: float = float(os.getenv("BRIDGE_OPCUA_MIN_INTERVAL", "0.05"))
# Path bombas: derivado de GlobalVars (Display: Application.GlobalFdDv)
_def_pumps_base = OPCUA_GLOBALVARS_BASE_PATH.replace("._GlobalOPC", "").replace(".OPC_UA", "") + ".GlobalFdDv"
OPCUA_PUMPS_BASE_PATH: str = os.getenv("OPCUA_PUMPS_BASE_PATH", _def_pumps_base)
PUMP_STRUCTURES: tuple = (
    "stHydrophorePump1", "stHydrophorePump2", "stBlackWaterOBDischargePump",
    "stFuelTransferPump2", "stFuelTransferPump1", "stCleanOilPump", "stDirtyOilPump",
    "stSanitaryPump1", "stSanitaryPump2", "stHotWaterCircPump1", "stHotWaterCircPump2",
    "stGreyWaterPump1", "stGreyWaterPump2", "stDeckWasherPump", "stFirePump",
    "stBilgePump", "stBlackWaterPump2",
)
PUMP_READ_FIELDS: tuple = ("udiTotalHours",)
# Paneles que se conectan al puente (Mirage): IP -> watchdog_index para UI_arrSysWatchdog
# watchdog_index 4-11 = paneles (15004-15011). 3 = Server (lo escribe el bridge). El PLC usa índices 1-based en NodeId (plc_bridge.py WATCHDOG_NODEID_INDEX_1BASED).
# Formato BRIDGE_STATIONS: "IP:watchdog_index:nombre" separados por coma. Ej: 192.168.10.24:4:HMI M.S.B.,...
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
    # Valores por defecto Mirage (mismo que station_config en Display). Índices 1-based: 4-11 = paneles.
    BRIDGE_STATION_CONFIG = {
        "192.168.10.24": {"name": "HMI M.S.B.", "watchdog_index": 4},
        "192.168.10.206": {"name": "HMI Bridge PC", "watchdog_index": 5},
        "192.168.10.202": {"name": "HMI Watch Room", "watchdog_index": 6},
        "192.168.10.198": {"name": "HMI Engine Room Lobby", "watchdog_index": 7},
        "192.168.10.203": {"name": "HMI Crew Mess", "watchdog_index": 8},
        "192.168.10.199": {"name": "HMI Chief Engineer Cabin", "watchdog_index": 9},
        "192.168.10.205": {"name": "HMI Wheelhouse Nav", "watchdog_index": 10},
        "192.168.10.207": {"name": "HMI Wing Station", "watchdog_index": 11},
    }

# Configuración de logging
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
