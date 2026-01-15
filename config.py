"""
Archivo de configuración para el servidor de datos históricos.
"""
import os
from typing import Optional

# Configuración de base de datos
DATABASE_PATH: str = os.getenv("DATABASE_PATH", "alarms_history.db")

# Configuración del PLC (OPC UA)
PLC_IP: str = os.getenv("PLC_IP", "192.168.11.11")
PLC_PORT: int = int(os.getenv("PLC_PORT", "4840"))
PLC_USERNAME: str = os.getenv("PLC_USERNAME", "admin")
PLC_PASSWORD: str = os.getenv("PLC_PASSWORD", "wago")

# Configuración de lectura
POLL_INTERVAL: float = float(os.getenv("POLL_INTERVAL", "0.5"))  # Intervalo de lectura en segundos

# Configuración de la API
API_HOST: str = os.getenv("API_HOST", "0.0.0.0")
API_PORT: int = int(os.getenv("API_PORT", "8000"))

# Configuración de reconexión
RECONNECT_DELAY: int = int(os.getenv("RECONNECT_DELAY", "5"))

# Configuración de logging
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
