"""
Archivo de configuración para el servidor de datos históricos.
"""
import os
from typing import Optional

# Configuración de base de datos
DATABASE_PATH: str = os.getenv("DATABASE_PATH", "alarms_history.db")

# Configuración del PLC (OPC UA)
PLC_IP: str = os.getenv("PLC_IP", "192.168.10.101")
PLC_PORT: int = int(os.getenv("PLC_PORT", "4840"))
PLC_USERNAME: str = os.getenv("PLC_USERNAME", "admin")
PLC_PASSWORD: str = os.getenv("PLC_PASSWORD", "wago")
OPCUA_NAMESPACE: int = int(os.getenv("OPCUA_NAMESPACE", "4"))
# Mismo path que el AMS: Application._GlobalOPC (arrays arrDigitalValues, arrRealValues, arrAlarmsStates, etc.)
OPCUA_GLOBALVARS_BASE_PATH: str = os.getenv(
    "OPCUA_GLOBALVARS_BASE_PATH",
    "|var|WAGO 750-8213 PFC200 G2 2ETH CAN.Application._GlobalOPC"
)
OPCUA_ALARMS_BASE_PATH: str = os.getenv(
    "OPCUA_ALARMS_BASE_PATH",
    "|var|WAGO 750-8213 PFC200 G2 2ETH CAN.Application._GlobalOPC"
)
OPCUA_ALARM_ARRAY_NAME: str = os.getenv("OPCUA_ALARM_ARRAY_NAME", "arrAlarmsStates")
# Eventos: mismo dispositivo GlobalOPC por defecto; en otros entornos puede ser GlobalAlarms (750-8210)
OPCUA_EVENTS_BASE_PATH: str = os.getenv(
    "OPCUA_EVENTS_BASE_PATH",
    "|var|WAGO 750-8213 PFC200 G2 2ETH CAN.Application._GlobalOPC"
)
OPCUA_EVENTS_ARRAY_NAME: str = os.getenv("OPCUA_EVENTS_ARRAY_NAME", "arrEvents")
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

# Configuración de logging
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
